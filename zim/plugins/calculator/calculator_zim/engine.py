"""Evaluate a bounded, decimal-only calculator language; never run Python code."""

import ast
from collections import Counter
from dataclasses import dataclass
from decimal import Context, Decimal, DecimalException, ROUND_CEILING, ROUND_FLOOR, localcontext
from io import StringIO
import operator
import tokenize


MAX_LINES = 200
MAX_LENGTH = 512
MAX_EXPONENT = 1000
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
             ast.Div: operator.truediv, ast.Mod: operator.mod}
FUNCTIONS = {'abs', 'sqrt', 'min', 'max', 'round', 'floor', 'ceil'}
RESULT_SEPARATOR = '\t⇒'


def syntax_spans(source):
    """Yield (kind, start, end) character offsets, even for incomplete formulas."""
    offset = 0
    for line in source.split('\n', MAX_LINES)[:MAX_LINES]:
        text = line[:MAX_LENGTH]
        try:
            for token in tokenize.generate_tokens(StringIO(text).readline):
                if token.type == tokenize.NUMBER:
                    kind = 'number'
                elif token.type == tokenize.NAME:
                    call = text[token.end[1]:].lstrip().startswith('(')
                    kind = 'function' if call and token.string in FUNCTIONS else 'variable'
                elif token.type == tokenize.COMMENT:
                    kind = 'comment'
                elif token.type == tokenize.OP and token.string in ('=', '+', '-', '*', '/', '%', '^', '**', '(', ')', ','):
                    kind = 'operator'
                else:
                    continue
                yield kind, offset + token.start[1], offset + token.end[1]
        except (tokenize.TokenError, SyntaxError):
            # Keep tokens already seen while a formula is still being typed.
            pass
        offset += len(line) + 1


class CalculationError(ValueError):
    pass


@dataclass(frozen=True)
class Result:
    value: str = ''
    error: str = ''

    def saved_text(self):
        return f'Error: {self.error}' if self.error else self.value


def format_number(value):
    if not -6 <= value.adjusted() <= 15:
        return str(value.normalize())
    return format(value, 'f')


def call_function(name, values):
    if name in ('min', 'max') and values:
        return (min if name == 'min' else max)(values)
    if name == 'round' and len(values) in (1, 2):
        digits = values[1] if len(values) == 2 else Decimal(0)
        if digits != digits.to_integral_value() or abs(digits) > 24:
            raise CalculationError('round requires an integer precision from −24 to 24')
        return round(values[0], int(digits))
    if len(values) == 1:
        value = values[0]
        if name == 'sqrt':
            if value < 0:
                raise CalculationError('square root requires a nonnegative number')
            return value.sqrt()
        if name == 'abs':
            return abs(value)
        if name in ('floor', 'ceil'):
            return value.to_integral_value(rounding=ROUND_FLOOR if name == 'floor' else ROUND_CEILING)
    raise CalculationError(f'wrong number of arguments for {name}')


def evaluate(source):
    """Return one result per source line, sharing definitions only within this block."""
    lines = source.split('\n')
    parsed = []
    for line in lines[:MAX_LINES]:
        text = line.strip().replace('^', '**')
        if not text or text.startswith('#'):
            parsed.append((None, '', '', ''))
            continue
        try:
            if len(text) > MAX_LENGTH:
                raise CalculationError(f'expression exceeds {MAX_LENGTH} characters')
            statements = ast.parse(text).body
            if len(statements) != 1:
                raise CalculationError('enter one expression per line')
            stmt = statements[0]
            if isinstance(stmt, ast.Expr):
                parsed.append((stmt.value, text, '', ''))
            elif (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                  and isinstance(stmt.targets[0], ast.Name)):
                name = stmt.targets[0].id
                if name in FUNCTIONS:
                    raise CalculationError(f'{name} is a built-in function')
                parsed.append((stmt.value, text, name, ''))
            else:
                raise CalculationError('use an expression or a variable assignment')
        except (SyntaxError, RecursionError):
            parsed.append((None, '', '', 'invalid expression'))
        except CalculationError as error:
            parsed.append((None, '', '', str(error)))

    counts = Counter(name for _, _, name, _ in parsed if name)
    definitions = {name: (node, text) for node, text, name, _ in parsed if name}
    visiting = set()
    values = {}
    failures = {}

    def variable(name):
        if name in visiting:
            raise CalculationError(f'circular reference involving {name}')
        if name not in definitions:
            raise CalculationError(f'unknown variable: {name}')
        if counts[name] != 1:
            raise CalculationError(f'duplicate variable: {name}')
        if name in failures:
            raise CalculationError(f'{name}: {failures[name]}')
        if name not in values:
            visiting.add(name)
            try:
                values[name] = expression(*definitions[name])
            except CalculationError as error:
                failures[name] = str(error)
                raise
            finally:
                visiting.remove(name)
        return values[name]

    def expression(node, text):
        try:
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return +Decimal(ast.get_source_segment(text, node).replace('_', ''))
            if isinstance(node, ast.Name):
                return variable(node.id)
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                value = expression(node.operand, text)
                return -value if isinstance(node.op, ast.USub) else value
            if isinstance(node, ast.BinOp):
                op = type(node.op)
                if op in OPERATORS or op == ast.Pow:
                    left = expression(node.left, text)
                    right = expression(node.right, text)
                    if op == ast.Pow:
                        if right != right.to_integral_value() or abs(right) > MAX_EXPONENT:
                            raise CalculationError(f'power requires an integer exponent from −{MAX_EXPONENT} to {MAX_EXPONENT}')
                        return left ** int(right)
                    if op in (ast.Div, ast.Mod) and not right:
                        raise CalculationError('division by zero')
                    return OPERATORS[op](left, right)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in FUNCTIONS and not node.keywords):
                return call_function(node.func.id, [expression(arg, text) for arg in node.args])
        except DecimalException as error:
            raise CalculationError('number outside calculator range or invalid numeric operation') from error
        raise CalculationError('unsupported expression')

    results = []
    with localcontext(Context(prec=28, Emin=-999, Emax=999)):
        for node, text, name, error in parsed:
            if node is None:
                results.append(Result(error=error))
                continue
            try:
                value = variable(name) if name else expression(node, text)
                results.append(Result(value=format_number(value)))
            except (CalculationError, RecursionError) as error:
                results.append(Result(error=str(error) if isinstance(error, CalculationError) else 'expression is too deeply nested'))
    if len(lines) > MAX_LINES:
        results.append(Result(error=f'only the first {MAX_LINES} lines are evaluated'))
        results.extend([Result()] * (len(lines) - MAX_LINES - 1))
    return results


def encode_source(source, results):
    lines = []
    for line, result in zip(source.split('\n'), results, strict=True):
        value = result.saved_text()
        suffix = ' ' + value if value else ''
        lines.append(f'{line}{RESULT_SEPARATOR}{suffix}\n')
    return ''.join(lines)


def decode_source(data, version):
    lines = data.removesuffix('\n').split('\n')
    if version == '1':
        lines = [line.rsplit(RESULT_SEPARATOR, 1)[0] for line in lines]
    return '\n'.join(lines)
