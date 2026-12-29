# Second-Hand Search Malaysia

Search CeX, Mudah and Carousell Malaysia for a second-hand product with one command. The program collects every result, sorts the results into categories (the product itself, accessories, wanted ads and so on) and saves them in one CSV file for Excel, Numbers or Google Sheets.

## Setup

You need [Python](https://www.python.org/downloads/) 3.9 or newer and [Google Chrome](https://www.google.com/chrome/). No account or API key is needed.

Download this repository, open a terminal in its folder and install two Python packages:

```bash
python3 -m pip install requests DrissionPage
```

Tested on macOS with Python 3.13. Windows and Linux have not been tested. On Windows, type `python` instead of `python3`.

## Usage

Put the product name in quotes:

```bash
python3 search_all.py "iphone 13"
```

If you leave the name out, the program asks for it:

```bash
python3 search_all.py
```

| Option | Meaning | Default |
|---|---|---|
| `--max 100` | Collect at most 100 items from each platform | No limit |
| `--only cex,mudah` | Search only these platforms (`cex`, `mudah`, `carousell`) | All three |

For example, a quick look at two platforms:

```bash
python3 search_all.py ps5 --max 100 --only cex,mudah
```

**Tip:** leave the storage size out of the search. `ipad air m4` works better than `ipad air m4 512gb`, because with the size included Mudah and CeX find far fewer listings and some matching items end up in `Other`. Filter the `Storage` column instead.

### While it runs

- CeX and Carousell open in a separate Chrome window, which closes by itself. Your normal Chrome is not affected.
- If a human verification page appears in that window, complete it by hand. The program waits up to 2 minutes, then skips that platform.
- Press Ctrl+C to stop early. Chrome closes and everything found so far is saved, which takes a few seconds. On macOS and Linux, Ctrl+Z does the same.

Example output:

```text
Searching for "iphone 13". Popular products take a few minutes (press Ctrl+C to stop early and save what was found)
✅ Mudah: 682 found, complete
✅ CeX: 96 found, complete
   Found so far: CeX 96, Mudah 682, Carousell 768
   ...
✅ Carousell: 4019 found, complete

Main product prices:
  CeX: 82 found, lowest RM1,300, median RM1,800
  Mudah: 664 found, lowest RM500, median RM1,200
  Carousell: 1818 found, lowest RM500, median RM1,499
Categories: Main product 2564, Low price 40, Accessory/Game 2063, Wanted/Rental/Repair 122, Other 8

Saved 4797 rows to /path/to/iphone_13_2026-12-29_175432.csv
```

## The CSV file

The file is saved in the same folder as `search_all.py`, and its name contains the search and the time. Rows are sorted by category, model, platform and price, with the lowest price first.

| Category | Contents |
|---|---|
| `Main product` | The product you searched for |
| `Low price` | Looks like the product but costs less than 30% of the median price: often a placeholder price such as RM1, a broken item or a possible scam |
| `Accessory/Game` | Cases, chargers, controllers, spare parts, games and similar items |
| `Wanted/Rental/Repair` | People looking to buy, rentals and repair services |
| `Other` | Results that do not match the product name |

If you search for an accessory or a game, such as `ps4 controller`, those items count as the main product.

| Column | Contents |
|---|---|
| `Category` | One of the categories above |
| `Model` | The version found in the title, such as `iphone 13 Pro Max` |
| `Platform` | `CeX`, `Mudah` or `Carousell` |
| `Price (RM)` | Price in Malaysian ringgit |
| `Title` | Title of the listing |
| `Condition` | `New`, `Like new`, `Good`, `Fair` or `Heavily used`, or just `Used` when the site gives no more detail |
| `Storage` | Storage size, if the title or description mentions one |
| `Location` | The seller's area, or `CeX online/store` |
| `Posted/Updated` | Carousell: time of posting. Mudah: last update. CeX: last price change |
| `Link` | Page of the listing |
| `Description` | The seller's text (Carousell: first 300 characters only). For CeX: online stock and what CeX pays for the item |
| `Site category` | Category on the original site |

The sites grade condition differently, so the program uses one scale. Carousell's "Lightly used" and "Well used" become `Good` and `Fair`, and CeX grades A, B and C become `Like new`, `Good` and `Fair`.

Titles and descriptions stay in the language the seller wrote them in.

## Speed and limits

- Popular products take longer. `iphone 13` (about 4,800 items) took 1.5 minutes, and `ps5` (about 20,000 items, mostly games and accessories) took 8 minutes.
- CeX shows at most 1,000 results per search and Carousell about 5,000. Bigger searches are split automatically, by category on CeX and by price on Carousell, so the rest is collected too.
- Mudah only shows the first 10,000 results of a search. Anything beyond that cannot be collected.
- The categories follow simple rules based on the title, the price and the site's own category, so expect some mistakes.
- If a platform changes its website, it may stop working here until the code is updated. The other platforms still finish.

## Responsible use

This program is for occasional, personal price checks. The `robots.txt` files of all three sites restrict automated access to their search pages, so check each site's terms before you use it for anything more. The listings belong to the sites and their sellers. Please do not republish them.
