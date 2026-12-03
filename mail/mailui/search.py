"""Compile Mailbox search syntax to parameterized SQLite FTS5 predicates."""

import re

from .morphology import russian_lemma


FIELDS = {'from': 'sender', 'to': 'recipients', 'subject': 'subject'}
OPERATORS = {'AND', 'OR', 'NOT'}
BARE_FIELDS = {field + ':' for field in FIELDS}
TOKEN = re.compile(r'([()])|(?:(from|to|subject):)?(?:"([^"]*)"|"([^"]*)$|([^\s()"]+))', re.IGNORECASE)
WORD = re.compile(r'[^\W_]')


def _tokens(query):
    for match in TOKEN.finditer(query.strip()):
        paren, field, phrase, unfinished, word = match.groups()
        if paren:
            yield paren, None
        elif word and not field and word.upper() in OPERATORS:
            yield word.upper(), None
        else:
            value = phrase if phrase is not None else unfinished if unfinished is not None else word
            if not value or not WORD.search(value) or (word and not field and word.lower() in BARE_FIELDS):
                continue
            literal = '"' + value.replace('"', '""') + '"'
            qualifier = FIELDS[field.lower()] + ':' if field else ''
            prefix = qualifier + literal + ('*' if phrase is None else '')
            lemma = russian_lemma(word) if word else None
            yield 'term', ('lemma', (prefix, f'{qualifier}"{lemma}"')) if lemma else prefix


class _Parser:
    def __init__(self, tokens):
        self.tokens = iter(tokens)
        self.kind, self.value = next(self.tokens, ('end', None))

    def take(self):
        value = self.value
        self.kind, self.value = next(self.tokens, ('end', None))
        return value

    @staticmethod
    def combine(operator, parts):
        return parts[0] if len(parts) == 1 else (operator, parts)

    def expression(self, depth=0):
        parts = [self.conjunction(depth)]
        while self.kind == 'OR':
            self.take()
            parts.append(self.conjunction(depth))
        return self.combine('OR', parts)

    def conjunction(self, depth):
        parts = [self.operand(depth)]
        while self.kind in ('AND', 'NOT', '(', 'term'):
            if self.kind == 'AND':
                self.take()
            parts.append(self.operand(depth))
        return self.combine('AND', parts)

    def operand(self, depth):
        if depth >= 24:
            raise ValueError('Search nesting is too deep')
        if self.kind == 'NOT':
            self.take()
            return ('NOT', [self.operand(depth + 1)])
        if self.kind == '(':
            self.take()
            expression = self.expression(depth + 1)
            if self.kind != ')':
                raise ValueError('Missing closing parenthesis')
            self.take()
            return expression
        if self.kind == 'term':
            return self.take()
        raise ValueError('Expected a search term')


def _compile(node):
    """A string is one FTS5 MATCH expression; a tuple is a SQL predicate and its parameters."""
    if isinstance(node, str):
        return node
    operator, children = node
    if operator == 'lemma':
        return ('''m.id IN (SELECT rowid FROM mail_index WHERE mail_index MATCH ?
                            UNION ALL SELECT rowid FROM mail_index_ru WHERE mail_index_ru MATCH ?)''', children)
    parts = [_compile(child) for child in children]
    if operator != 'NOT' and all(isinstance(part, str) for part in parts):
        return '(' + f' {operator} '.join(parts) + ')'
    sql, params = zip(*map(_predicate, parts))
    expression = f'NOT ({sql[0]})' if operator == 'NOT' else f' {operator} '.join(sql)
    return f'({expression})', tuple(value for values in params for value in values)


def _predicate(part):
    if isinstance(part, str):
        return 'm.id IN (SELECT rowid FROM mail_index WHERE mail_index MATCH ?)', (part,)
    return part


def search_filter(query):
    """Return a predicate for alias m. Incomplete/malformed queries match nothing."""
    if not query.strip():
        return '1', ()
    tokens = []
    for token in _tokens(query):
        if len(tokens) == 256:
            return '0', ()
        tokens.append(token)
    parser = _Parser(tokens)
    try:
        expression = parser.expression()
    except ValueError:
        return '0', ()
    return _predicate(_compile(expression)) if parser.kind == 'end' else ('0', ())
