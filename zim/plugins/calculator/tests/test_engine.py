import unittest

from engine import MAX_LINES, Result, decode_source, encode_source, evaluate, syntax_spans


class CalculatorTest(unittest.TestCase):
    def test_syntax_spans_use_character_offsets_and_continue_after_incomplete_lines(self):
        source = 'café = sqrt(1_000.0e-2 # in progress\ncafé ^ 2\nabs + unknown(3)'
        spans = [(kind, source[start:end]) for kind, start, end in syntax_spans(source)]
        self.assertEqual(spans, [
            ('variable', 'café'), ('operator', '='), ('function', 'sqrt'), ('operator', '('),
            ('number', '1_000.0e-2'), ('comment', '# in progress'),
            ('variable', 'café'), ('operator', '^'), ('number', '2'),
            ('variable', 'abs'), ('operator', '+'), ('variable', 'unknown'), ('operator', '('),
            ('number', '3'), ('operator', ')'),
        ])
        self.assertEqual(list(syntax_spans('\n' * MAX_LINES + '9')), [])

    def test_change_recalculates_forward_references_and_keeps_decimal_places(self):
        source = 'total = price * quantity\nprice = 12.50\nquantity = 3'
        self.assertEqual(evaluate(source), [Result('37.50'), Result('12.50'), Result('3')])
        self.assertEqual(evaluate(source.replace('= 3', '= 4'))[0], Result('50.00'))
        self.assertEqual(evaluate('0.1 + 0.2'), [Result('0.3')])

    def test_arithmetic_and_functions(self):
        for formula, expected in (
            ('2 + 3 * 4', '14'), ('-2^2', '-4'), ('2^3^2', '512'), ('7 % 4', '3'),
            ('sqrt(3^2 + 4^2)', '5'), ('round(2 / 3, 2)', '0.67'),
            ('min(abs(-4), max(1, 2))', '2'), ('floor(-1.2) + ceil(1.2)', '0'),
        ):
            with self.subTest(formula=formula):
                self.assertEqual(evaluate(formula), [Result(expected)])

    def test_bad_rows_do_not_stop_independent_calculations(self):
        source = 'a = b + 1\nb = a + 1\nc = 1\nc = 2\nc + 1\n1 / 0\nunknown\nround(2, 1.5)\n4 + 5'
        results = evaluate(source)
        for result, reason in zip(results, ('circular', 'circular', 'duplicate', 'duplicate', 'duplicate',
                                             'division by zero', 'unknown variable', 'integer precision')):
            self.assertIn(reason, result.error)
        self.assertEqual(results[-1], Result('9'))
        self.assertIn('unknown variable', evaluate('c')[0].error)

    def test_non_numeric_syntax_and_unbounded_operations_are_rejected(self):
        for formula in ('abs.__call__(1)', '[1, 2]', 'True', '2^1000000', '1e1000000', '1' * 513):
            with self.subTest(formula=formula):
                self.assertTrue(evaluate(formula)[0].error)

    def test_saved_results_are_readable_but_ignored_on_reopen(self):
        source = '# math\n\nx = 2^2\n}}}\n# field\t⇒ delimiter\n'
        data = encode_source(source, evaluate(source))
        self.assertIn('x = 2^2\t⇒ 4\n', data)
        self.assertEqual(decode_source(data.replace('⇒ 4', '⇒ 999'), '1'), source)
        self.assertEqual(decode_source('x = 2\n', ''), 'x = 2')
