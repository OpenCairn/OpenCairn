#!/usr/bin/env python3
"""List weekly provenance candidates without reading targets or changing flags."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import stat


def calendar_day(value, field):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except ValueError:
        pass
    raise ValueError(f'invalid {field} date (expected YYYY-MM-DD)')


def flag_day(path):
    # Step 4 permits both legacy tag slugs and digest-suffixed names.
    name = re.fullmatch(r'([0-9]{4}-[0-9]{2}-[0-9]{2})-.+\.md', path.name)
    if not name:
        raise ValueError('malformed flag filename')
    day = calendar_day(name[1], 'filename')

    text = path.read_text(encoding='utf-8')
    header = re.match(r'\A---\n(.*?)\n---(?:\n|$)', text, re.S)
    if not header:
        raise ValueError('missing or malformed frontmatter')
    dates = re.findall(r'^date:(.*)$', header[1], re.M)
    if len(dates) != 1:
        raise ValueError('missing or duplicate frontmatter date')
    recorded = calendar_day(dates[0].strip(), 'frontmatter')
    if recorded != day:
        raise ValueError(f'frontmatter date {recorded} conflicts with filename date {day}')

    tags = re.findall(r'^tag:(.*)$', header[1], re.M)
    if len(tags) != 1 or not tags[0].strip() or re.search(r'[|`]', tags[0]):
        raise ValueError('missing, duplicate or invalid tag')
    products = re.search(r'^## Work Products\n(.*?)(?=^## |\Z)', text[header.end():], re.M | re.S)
    if not products or any(line.strip() and not line.startswith('- ')
                           for line in products[1].splitlines()):
        raise ValueError('missing or malformed Work Products section')
    return day


def select_flags(pending, review):
    result = {'review_date': review.isoformat(), 'directory': 'present',
              'earlier': [], 'same_day': [], 'held': {}}
    try:
        paths = sorted(pending.iterdir())
    except FileNotFoundError:
        result['directory'] = 'missing'
        return result

    for path in paths:
        if path.name.startswith('.') or path.suffix != '.md':
            continue
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('not a regular flag file')
            day = flag_day(path)
            if day > review:
                raise ValueError('future date')
            result['earlier' if day < review else 'same_day'].append(str(path))
        except (OSError, UnicodeError):
            result['held'][str(path)] = 'unreadable flag'
        except ValueError as error:
            result['held'][str(path)] = str(error)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vault', type=Path, required=True)
    parser.add_argument('--review-date', required=True)
    args = parser.parse_args()
    try:
        review = calendar_day(args.review_date, 'review')
        vault = args.vault.resolve(strict=True)
        print(json.dumps(select_flags(vault / '07 System/.Provenance/pending', review)))
    except (OSError, ValueError) as error:
        parser.error(str(error))
