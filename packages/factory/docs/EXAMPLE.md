# One finished example

This change was made by the factory on 21 to 27 December 2026, in a small private practice project with a `pager` module. `codex` built it and `agy` reviewed it. The texts are shortened; the code is unchanged. The change stayed on the computer and was not published. You can read [the whole change](example/change.diff) and [the draft the factory wrote for it](example/draft.md), both unedited. The draft is in the older, shorter layout. Its first lines are the builder's own words, written before the factory's test run; the table below them shows that run, which passed.

It was made before the stricter test checks existed. We ran the tests again by hand on a fresh copy: all 10 passed, and 6,560 combinations of inputs gave the same rows as a separately written check.

## 1. The request

> **Show a compact row of page links.** Screens with many pages need a compact row of page links, such as `1 ... 4 5 [6] 7 8 ... 20`, instead of every page number. It should work for short and very long lists, and it must be easy to use from both a web template and a plain-text report.
>
> Still open:
> - How many neighbours to show around the current page, and whether callers can change it.
> - How gaps are represented in the result.
> - What happens when a gap would hide only one page.
> - What happens when the current page is out of range, or there are no items.

## 2. The description and the questions

The factory decided that this needed a description first. It wrote one, stopped, and asked. The request had already named most of the open points. The factory turned them into precise questions and added the second one, which the request had not mentioned:

| Question | Answer by a person |
|---|---|
| Two neighbours on each side by default? Can callers change it? | Two. Callers can pass any number from zero up |
| Take the number of pages, or the number of items? | The number of pages. Leave `page_count` as it is |
| What does the result look like? | A list of entries: a page, the current page, or a gap |
| What if a gap would hide only one page? | Show that page |
| What if the current page is out of range, or there are no pages? | An error; an empty row |

## 3. The change

47 lines of code and 78 lines of tests. A first run ran out of time. This is the second run, which passed on its first attempt. The heart of it:

```python
nearby = range(
    max(2, current_page - neighbours),
    min(total_pages, current_page + neighbours + 1),
)
row: list[PageLink] = []
previous = 0
for page in chain((1,), nearby, (total_pages,)):
    if page == previous:
        continue
    distance = page - previous
    if distance == 2:
        row.append({"kind": "page", "page": previous + 1})
    elif distance > 2:
        row.append({"kind": "gap", "page": None})
    row.append({"kind": "current" if page == current_page else "page", "page": page})
    previous = page
return row
```

## 4. The checks

| Check | Exit code |
|---|---|
| Tests before the change | 0 (2 passed) |
| Tests after the change | 0 (10 passed) |

## 5. The review by the other AI

> Matches the request, the approved description and every decision. Merge risk is low. Two minor points:
>
> - One test checks only the page numbers, not whether an entry is a page or a gap. A mistake there would go unnoticed.
> - The type of an entry could be stricter, so that a type checker knows a page always has a number.

Both points are fair, and neither stops the change. A person decides what to do with them.

## What went wrong on the way

The first try hit the 10-minute limit, and what the builder had said by then was lost. `factory retry` repeated only that step. The cause (`codex` needing minutes for a full temporary folder on Windows) and the lost output are both fixed now.
