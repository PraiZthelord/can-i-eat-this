# Attribution

This project uses data from **[Open Food Facts](https://world.openfoodfacts.org)**, a free,
crowdsourced database of food products from around the world.

## Licences

- **Database:** [Open Database Licence (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
  Individual contents of the database are under the
  [Database Contents Licence](https://opendatacommons.org/licenses/dbcl/1-0/).
  ODbL is share-alike: any derived database we publish must stay under the same licence.
- **Product images:** [Creative Commons Attribution-ShareAlike (CC BY-SA)](https://creativecommons.org/licenses/by-sa/3.0/).
  Product photos may contain third-party copyrighted graphics (logos, artwork).

See the Open Food Facts [terms of use and licences](https://world.openfoodfacts.org/terms-of-use)
for the authoritative wording.

## How this project uses it

- A sample of products with English ingredients text and an ingredients photo is downloaded
  through the official API into `data/raw/`, which is git-ignored. Images are not committed.
- Open Food Facts entries are crowdsourced and can be wrong. The evaluation labels in `eval/`
  are hand-checked by the project owner against the photos.
- Any example images shown in the README are credited to their Open Food Facts contributors.
