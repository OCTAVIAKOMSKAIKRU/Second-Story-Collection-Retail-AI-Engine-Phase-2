# Item photos

Only the team's own photos of the actual piece go here. Not photos copied from other shops,
manufacturers or marketplaces: those belong to someone else, and a buyer of a one-of-a-kind item
must see *that* item, marks and all.

To add one:

1. Photograph the piece in daylight against a plain wall or sheet; include one close-up of any
   mark mentioned in its condition notes.
2. Crop square and export at about 1200 x 1200 px as `.jpg` or `.webp` (under ~300 KB).
   Phone photos carry location data: export a copy, which drops it on most phones, or strip EXIF.
3. Name it after the item id, e.g. `SSC-0007.jpg`, and save it in this folder.
4. In `data/catalog.json`, on that item add:
   `"photo": "SSC-0007.jpg", "photo_source": "own", "photo_alt": "Brass reading lamp with a cream shade"`
5. Run `python -m pytest -q`. The catalogue gate refuses a photo that is missing, not marked
   `own`, or has no description.
