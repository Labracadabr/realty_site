"""Create draft listings from a folder of folders: one sub-folder = one property.

    python manage.py import_folders /path/to/dir [--user its_dmitrii] [--region north-bali]

Folder name hints: "2000m umeanyar" -> 2000 m², location "Umeanyar"; "island" -> type Island.
Photos (jpg/png/webp/...) go to the gallery (WebP, first = cover), mp4/mov/webm become video files.
Everything is created as DRAFT; a folder whose listing title already exists is skipped,
so the command is safe to re-run.
"""

import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from listings.models import Property, PropertyImage, PropertyVideo, Region

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".m4v"}
AREA_RE = re.compile(r"(\d[\d.,\s]*)\s*(m2|m²|m|sqm)\b", re.I)


def natural_key(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def parse_name(name):
    """'2000m umeanyar' -> (2000, 'Umeanyar', 'land'); 'Island' -> (None, '', 'island')."""
    area, rest = None, name
    if m := AREA_RE.search(name):
        area = int(re.sub(r"\D", "", m.group(1)))
        rest = (name[: m.start()] + name[m.end() :]).strip(" -_,")
    kind = Property.Kind.ISLAND if "island" in name.lower() else Property.Kind.LAND
    location = "" if kind == Property.Kind.ISLAND and rest.lower() == "island" else rest.strip().title()
    return area, location, kind


class Command(BaseCommand):
    help = "Create draft properties from sub-folders of photos/videos (one folder = one listing)."

    def add_arguments(self, parser):
        parser.add_argument("root", help="Directory whose sub-folders are listings")
        parser.add_argument("--user", help="Username to set as author / responsible agent")
        parser.add_argument("--region", default="north-bali", help="Region slug (created if missing)")
        parser.add_argument("--skip", nargs="*", default=["test imgs"], help="Folder names to ignore")
        parser.add_argument("--dry-run", action="store_true", help="Only show what would be created")

    def handle(self, root, user=None, region="north-bali", skip=(), dry_run=False, **opts):
        root = Path(root)
        if not root.is_dir():
            raise CommandError(f"Not a directory: {root}")

        author = None
        if user:
            author = get_user_model().objects.filter(username=user).first()
            if not author:
                raise CommandError(f"No such user: {user}")

        skip = {s.lower() for s in skip}
        folders = sorted((d for d in root.iterdir() if d.is_dir() and d.name.lower() not in skip), key=natural_key)
        if not folders:
            raise CommandError(f"No sub-folders in {root}")

        region_obj = None
        if not dry_run:
            region_obj = Region.objects.filter(slug=region).first() or Region.objects.create(
                slug=region, name=region.replace("-", " ").title()
            )

        created = 0
        for folder in folders:
            files = sorted((f for f in folder.iterdir() if f.is_file()), key=natural_key)
            images = [f for f in files if f.suffix.lower() in IMAGE_EXT]
            videos = [f for f in files if f.suffix.lower() in VIDEO_EXT]
            area, location, kind = parse_name(folder.name)
            title = folder.name.strip()

            line = f"{folder.name!r}: {len(images)} photo(s), {len(videos)} video(s), area={area or "?"} m2, kind={kind}"
            if Property.objects.filter(title=title).exists():
                self.stdout.write(self.style.WARNING(f"skip (exists) {line}"))
                continue
            if dry_run:
                self.stdout.write(f"would create {line}")
                continue

            prop = self._create(title, area, location, kind, region_obj, author, images, videos)
            created += 1
            self.stdout.write(self.style.SUCCESS(f"{prop.ref} created  {line}"))

        self.stdout.write(f"Done: {created} listing(s) created as drafts.")

    @transaction.atomic
    def _create(self, title, area, location, kind, region, author, images, videos):
        prop = Property.objects.create(
            title=title,
            title_en=title,
            kind=kind,
            region=region,
            location=location or "TBD",
            land_area_m2=area or 0,
            status=Property.Status.DRAFT,
            price_on_request=True,
            beachfront=kind == Property.Kind.ISLAND,
            created_by=author,
            responsible=author,
        )
        for i, path in enumerate(images):
            with path.open("rb") as fh:
                PropertyImage.objects.create(property=prop, image=File(fh, name=path.name), order=i, is_cover=i == 0)
        for i, path in enumerate(videos):
            with path.open("rb") as fh:
                PropertyVideo.objects.create(property=prop, file=File(fh, name=path.name), order=i)
        prop.default_share_link()
        return prop
