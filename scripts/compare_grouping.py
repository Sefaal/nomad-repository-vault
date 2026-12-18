"""Offline estimate for one Markdown source. No uploads or model calls."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from knowledge import split_files


def groups(files, budget):
    """Pack adjacent sections, leaving oversized single sections intact."""
    current = ''
    for file in files:
        candidate = current + '\n\n' + file if current else file
        if current and len(candidate.encode()) > budget:
            yield current
            current = file
        else:
            current = candidate
    if current:
        yield current


def compare(source, queries, prefix=0):
    files = list(split_files("x" * prefix + 'Repository FAQ\n', ['FAQ.md\n' + source + '\nArchived source https://example.invalid/FAQ.md'], 'help'))
    for budget in (0, 2800, 8192, 16384):
        docs = list(groups(files, budget))
        passages = []
        for doc in docs:
            for start in range(0, len(doc), 2700):
                passages.append(doc[start:start + 3000].casefold())
                if start + 3000 >= len(doc):
                    break
        hits = [sum(all(term.casefold() in passage for term in query.split('|'))
                    for passage in passages) for query in queries]
        print(budget or 'original', len(docs), 'files', len(passages),
              'estimated passages, matching passages per query', hits)


if __name__ == '__main__':
    original = Path(sys.argv[1]).read_text(encoding='utf-8')
    compact = re.sub(r'(?m)^\|.*$', lambda row: re.sub(' {2,}', ' ', row[0]), original)
    for label, text in [('original rows', original), ('compact rows', compact)]:
        for size in (0, 100, 250):
            print(label, 'extra header characters', size)
            compare(text, sys.argv[2:], size)
