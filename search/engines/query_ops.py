"""
search/engines/query_ops.py — Query tokenisation and ``OR`` expansion.

Tavily and Exa have no ``OR`` operator, and DuckDuckGo handles multi-branch
queries unpredictably. Expanding ``OR`` (and ``|``) into separate searches lets
every search engine cover each alternative consistently — both inside the AI
Query Planner and in direct CLI/TUI searches (such as phone footprint dorks).
"""

MAX_OR_SEARCHES = 3       # separate searches one query with OR may run
OR_EXPANSION_LIMIT = 20   # alternatives kept while expanding nested groups


def query_tokens(query: str) -> list[str]:
    """
    Splits a search query into terms, parentheses and ``OR`` markers.

    A quoted phrase stays one term together with any prefix attached to it
    (``intitle:"a b"``, ``-"a b"``), so an ``OR`` inside quotes is plain text.
    ``|`` counts as ``OR``; a lowercase ``or`` is an ordinary word, as on web
    search engines. An unclosed quote runs to the end of the query.
    """
    tokens: list[str] = []
    i, n = 0, len(query)
    while i < n:
        ch = query[i]
        if ch.isspace():
            i += 1
        elif ch in "()|":
            tokens.append("OR" if ch == "|" else ch)
            i += 1
        else:
            start = i
            while i < n and not query[i].isspace() and query[i] not in "()|":
                if query[i] == '"':
                    close = query.find('"', i + 1)
                    i = n if close < 0 else close + 1
                else:
                    i += 1
            tokens.append(query[start:i])
    return tokens


def or_alternatives(query: str) -> list[str]:
    """
    Expands ``OR`` into the separate queries it stands for.

    Follows web search precedence: ``OR`` joins the term or parenthesised group
    on each side of it, and every other term applies to all alternatives, so
    ``site:x.com "Ann Lee" OR "A. Lee"`` gives ``site:x.com "Ann Lee"`` and
    ``site:x.com "A. Lee"``. A query without ``OR`` comes back unchanged as the
    only item.
    """
    tokens = query_tokens(query)
    if "OR" not in tokens:
        return [query]
    pos = 0

    def atom() -> list[list[str]]:
        nonlocal pos
        token = tokens[pos]
        pos += 1
        if token != "(":
            return [[token]]
        inner = sequence()
        if pos < len(tokens):      # the closing ")"
            pos += 1
        return inner

    def item() -> list[list[str]]:
        nonlocal pos
        options = atom()
        while (pos + 1 < len(tokens) and tokens[pos] == "OR"
               and tokens[pos + 1] not in (")", "OR")):
            pos += 1
            options = (options + atom())[:OR_EXPANSION_LIMIT]
        return options

    def sequence() -> list[list[str]]:
        nonlocal pos
        combos: list[list[str]] = [[]]
        while pos < len(tokens) and tokens[pos] != ")":
            if tokens[pos] == "OR":    # nothing on its left to join
                pos += 1
                continue
            options = item()
            combos = [c + o for c in combos for o in options][:OR_EXPANSION_LIMIT]
        return combos

    combos: list[list[str]] = [[]]
    while pos < len(tokens):
        part = sequence()
        combos = [c + p for c in combos for p in part][:OR_EXPANSION_LIMIT]
        pos += 1                       # an unmatched ")" ends a sequence early
    queries = [" ".join(terms) for terms in combos if terms]
    return list(dict.fromkeys(queries)) or [query]
