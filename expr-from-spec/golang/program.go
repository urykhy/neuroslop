package expr

import (
	"cmp"
	"errors"
	"fmt"
	"math"
	"strconv"
	"strings"
)

func condition(value bool) int64 {
	if value {
		return 1
	}
	return 0
}

func compare(op tokenKind, order int) int64 {
	switch op {
	case tokenLT:
		return condition(order < 0)
	case tokenLE:
		return condition(order <= 0)
	case tokenGT:
		return condition(order > 0)
	case tokenGE:
		return condition(order >= 0)
	case tokenEQ:
		return condition(order == 0)
	case tokenNE:
		return condition(order != 0)
	default:
		panic("unhandled comparison operator")
	}
}

// program is the pure-Go equivalent of an owned relocated rule. Its closure
// keeps any compiled operands alive for as long as the rule is reachable.
type program struct {
	entry intEntry
}

type intEntry func(*EvaluationContext) int64
type doubleEntry func(*EvaluationContext) float64
type boolEntry func(*EvaluationContext) bool
type stringEntry func(*EvaluationContext) string

type lowered struct {
	integer     intEntry
	double      doubleEntry
	text        stringEntry
	pending     string // A bare read is assigned a slot only after its context is known.
	identity    int
	textDerived bool
}

func (v lowered) asDouble() doubleEntry {
	if v.double != nil {
		return v.double
	}
	return func(context *EvaluationContext) float64 { return float64(v.integer(context)) }
}

func (v lowered) truth() boolEntry {
	if v.text != nil {
		return func(context *EvaluationContext) bool {
			v.text(context)
			return true
		}
	}
	if v.double != nil {
		return func(context *EvaluationContext) bool { return v.double(context) != 0 }
	}
	return func(context *EvaluationContext) bool { return v.integer(context) != 0 }
}

func newProgram(entry intEntry) (program, error) {
	if entry == nil {
		return program{}, errors.New("missing rule entry")
	}
	return program{entry: entry}, nil
}

func compile(source string) (program, error) {
	return (&compiler{bypassTyped: true, bypassOperation: true}).compile(source)
}

func (c *compiler) compile(source string) (program, error) {
	node, err := parse(source)
	if err != nil {
		return program{}, err
	}
	value, err := c.lower(node)
	if err != nil {
		return program{}, err
	}
	value = c.resolve(value)
	c.entryIdentity = value.identity
	if value.double != nil {
		return newProgram(func(context *EvaluationContext) int64 {
			result, valid := intFromFloat(value.double(context))
			if !valid {
				context.fail("double result out of int64 range")
			}
			return result
		})
	}
	if value.text != nil {
		return program{}, errors.New("string-valued final expression")
	}
	return newProgram(value.integer)
}

func (c *compiler) lower(node expression) (lowered, error) {
	switch node := node.(type) {
	case integerLiteral:
		return c.identify(lowered{integer: func(*EvaluationContext) int64 { return node.value }}, "literal", strconv.FormatInt(node.value, 10)), nil
	case doubleLiteral:
		return c.identify(lowered{double: func(*EvaluationContext) float64 { return node.value }}, "literal",
			strconv.FormatUint(math.Float64bits(node.value), 16)), nil
	case stringLiteral:
		return c.identify(lowered{text: func(*EvaluationContext) string { return node.value }}, "literal", node.value), nil
	case parameter:
		return lowered{pending: node.name}, nil
	case group:
		return c.lower(node.child)
	case call:
		return c.lowerCall(node)
	case binary:
		return c.lowerBinary(node)
	case negation:
		operand, err := c.lower(node.operand)
		if err != nil {
			return lowered{}, err
		}
		operand = c.resolve(operand)
		truth := operand.truth()
		return c.identify(lowered{integer: unaryOperation(c, "not", truth, func(_ *EvaluationContext, value bool) int64 {
			return condition(!value)
		})}, "not", "", operand), nil
	case conditional:
		return c.lowerConditional(node, false)
	default:
		panic("unhandled parsed expression node")
	}
}

func (c *compiler) lowerCall(node call) (lowered, error) {
	if field := utcFields[node.name]; field != nil && len(node.args) == 1 {
		return c.lowerUTCField(node.name, node.args[0], field)
	}
	switch {
	case (node.name == "now" || node.name == "current_datetime") && len(node.args) == 0:
		return c.identify(lowered{text: (*EvaluationContext).nowText}, "now", ""), nil
	case node.name == "datetimeDiff" && len(node.args) == 2:
		left, err := c.lowerText(node.args[0])
		if err != nil {
			return lowered{}, err
		}
		right, err := c.lowerText(node.args[1])
		if err != nil {
			return lowered{}, err
		}
		return c.identify(lowered{integer: binaryOperation(c, "datetimeDiff", left.text, right.text, utcDifference)}, "datetimeDiff", "", left, right), nil
	case strings.EqualFold(node.name, "like") && (len(node.args) == 2 || len(node.args) == 3):
		return c.lowerLike(node.args)
	case node.name == "double" && len(node.args) == 1:
		if param, ok := node.args[0].(parameter); ok {
			return c.read(param.name, doubleKind), nil
		}
		return lowered{}, errors.New("double requires a parameter")
	case node.name == "length" && len(node.args) == 1:
		arg, err := c.lowerText(node.args[0])
		if err != nil {
			return lowered{}, err
		}
		return c.identify(lowered{integer: unaryOperation(c, "length", arg.text, func(_ *EvaluationContext, text string) int64 {
			return int64(len(text))
		})}, "length", "", arg), nil
	case node.name == "substr" && len(node.args) == 3:
		start, startOK := node.args[1].(integerLiteral)
		length, lengthOK := node.args[2].(integerLiteral)
		if !startOK || !lengthOK || start.value < 0 || length.value < 0 {
			return lowered{}, errors.New("substr requires nonnegative integer literal indices")
		}
		arg, err := c.lowerText(node.args[0])
		if err != nil {
			return lowered{}, err
		}
		slice := unaryOperation(c, fmt.Sprintf("substr(…, %d, %d)", start.value, length.value), arg.text, func(_ *EvaluationContext, text string) string {
			return substring(text, start.value, length.value)
		})
		if param, ok := node.args[0].(parameter); ok {
			key := substringKey{slot: c.layout.intern(param.name, stringKind), start: start.value, length: length.value}
			slice = cachedSubstring(key, slice)
		}
		return c.identify(lowered{text: slice}, "substr", fmt.Sprintf("%d:%d", start.value, length.value), arg), nil
	default:
		return lowered{}, fmt.Errorf("unknown function or wrong arity: %s", node.name)
	}
}

type substringKey struct {
	slot          int
	start, length int64
}

func cachedSubstring(key substringKey, evaluate stringEntry) stringEntry {
	return func(context *EvaluationContext) string {
		if text, ok := context.substrings[key]; ok {
			return text
		}
		text := evaluate(context)
		if context.diagnostic == "" {
			if context.substrings == nil {
				context.substrings = make(map[substringKey]string)
			}
			context.substrings[key] = text
		}
		return text
	}
}

func substring(text string, start, length int64) string {
	if start >= int64(len(text)) {
		return ""
	}
	text = text[start:]
	return text[:min(length, int64(len(text)))]
}

func (c *compiler) lowerText(node expression) (lowered, error) {
	switch node := node.(type) {
	case parameter:
		return c.read(node.name, stringKind), nil
	case group:
		return c.lowerText(node.child)
	case conditional:
		return c.lowerConditional(node, true)
	default:
		value, err := c.lower(node)
		if err == nil && value.text == nil {
			err = errors.New("expected a string operand")
		}
		return value, err
	}
}

func (c *compiler) lowerConditional(node conditional, requireText bool) (value lowered, err error) {
	test, err := c.lower(node.test)
	if err != nil {
		return lowered{}, err
	}
	if test.text != nil {
		return lowered{}, errors.New("conditional test must be numeric")
	}
	test = c.resolve(test)
	var yes, no lowered
	if requireText {
		yes, err = c.lowerText(node.yes)
		if err == nil {
			no, err = c.lowerText(node.no)
		}
	} else {
		yes, no, err = c.lowerPair(node.yes, node.no, true, true)
	}
	if err != nil {
		return lowered{}, err
	}
	yes, no = c.resolve(yes), c.resolve(no)
	defer func() { value = c.identify(value, "conditional", "", test, yes, no) }()
	if yes.text != nil {
		return lowered{text: choose(c, test.truth(), yes.text, no.text)}, nil
	}
	if yes.double != nil || no.double != nil {
		return lowered{double: choose(c, test.truth(), yes.asDouble(), no.asDouble())}, nil
	}
	return lowered{integer: choose(c, test.truth(), yes.integer, no.integer)}, nil
}

func choose[T any](c *compiler, test boolEntry, yes, no func(*EvaluationContext) T) func(*EvaluationContext) T {
	if c.options.Trace {
		return func(context *EvaluationContext) (result T) {
			start := context.traceBegin()
			selected := test(context)
			args := "[<unavailable>, <skipped>, <skipped>]"
			if context.diagnostic == "" {
				branch := no
				if selected {
					branch = yes
				}
				result = branch(context)
				arg := "<unavailable>"
				if context.diagnostic == "" && !context.traceTruncated {
					arg = traceValue(result)
				}
				args = "[false, <skipped>, " + arg + "]"
				if selected {
					args = "[true, " + arg + ", <skipped>]"
				}
			}
			context.traceOperation("?:", args, result, start)
			return result
		}
	}
	return func(context *EvaluationContext) T {
		value := test(context)
		if context.diagnostic != "" {
			var zero T
			return zero
		}
		if value {
			return yes(context)
		}
		return no(context)
	}
}

func (c *compiler) lowerPair(lhs, rhs expression, inferPeer, inferText bool) (left, right lowered, err error) {
	left, err = c.lower(lhs)
	if err != nil {
		return
	}
	right, err = c.lower(rhs)
	if err != nil || !inferPeer {
		return
	}
	if p, ok := lhs.(parameter); ok && right.double != nil {
		left = c.read(p.name, doubleKind)
	}
	if p, ok := rhs.(parameter); ok && left.double != nil {
		right = c.read(p.name, doubleKind)
	}
	if inferText && left.text == nil && right.text != nil {
		left, err = c.lowerText(lhs)
	}
	if inferText && err == nil && right.text == nil && left.text != nil {
		right, err = c.lowerText(rhs)
	}
	return
}

func combine[L, R, Out any](left func(*EvaluationContext) L, right func(*EvaluationContext) R, apply func(*EvaluationContext, L, R) Out) func(*EvaluationContext) Out {
	return func(context *EvaluationContext) (result Out) {
		a := left(context)
		if context.diagnostic != "" {
			return result
		}
		b := right(context)
		if context.diagnostic != "" {
			return result
		}
		return apply(context, a, b)
	}
}

func (c *compiler) lowerBinary(node binary) (value lowered, err error) {
	op := node.op
	name := operatorText(op)
	logical := op == tokenAnd || op == tokenOr
	arithmetic := op == tokenPlus || op == tokenMinus
	left, right, err := c.lowerPair(node.left, node.right, !logical, !arithmetic)
	if err != nil {
		return lowered{}, err
	}
	if arithmetic {
		if timestampParameter(node.left, node.right, op) {
			left, err = c.lowerText(node.left)
		}
		if err == nil && timestampParameter(node.right, node.left, op) {
			right, err = c.lowerText(node.right)
		}
		if err != nil {
			return lowered{}, err
		}
	}
	left, right = c.resolve(left), c.resolve(right)
	defer func() {
		if err != nil {
			return
		}
		value = c.identify(value, "binary", strconv.Itoa(int(op)), left, right)
		if !logical && !arithmetic && value.textDerived {
			value.integer = c.cachePredicate(value.identity, name, value.integer)
		}
	}()
	if arithmetic && (left.text != nil || right.text != nil) {
		return c.lowerUTCArithmetic(op, left, right)
	}
	if logical {
		// A common logical expression joins integer predicates. Call their
		// entries directly instead of adding a truth-conversion closure per arm.
		if !c.options.Trace && left.integer != nil && right.integer != nil {
			lhs, rhs := left.integer, right.integer
			shortCircuitOn := op == tokenOr
			return lowered{integer: func(context *EvaluationContext) int64 {
				a := lhs(context) != 0
				if context.diagnostic != "" {
					return 0
				}
				if a == shortCircuitOn {
					return condition(a)
				}
				return condition(rhs(context) != 0)
			}}, nil
		}
		lhs, rhs := left.truth(), right.truth()
		if c.options.Trace {
			return lowered{integer: func(context *EvaluationContext) (result int64) {
				start := context.traceBegin()
				a, argA, argB := lhs(context), "<unavailable>", "<skipped>"
				if context.diagnostic == "" {
					argA = strconv.FormatBool(a)
					result = condition(a)
					if op == tokenAnd && a || op == tokenOr && !a {
						b := rhs(context)
						argB = "<unavailable>"
						if context.diagnostic == "" {
							argB = strconv.FormatBool(b)
							result = condition(b)
						}
					}
				}
				context.traceOperation(name, "["+argA+", "+argB+"]", result, start)
				return result
			}}, nil
		}
		return lowered{integer: func(context *EvaluationContext) int64 {
			a := lhs(context)
			if context.diagnostic != "" {
				return 0
			}
			if op == tokenAnd && !a || op == tokenOr && a {
				return condition(a)
			}
			return condition(rhs(context))
		}}, nil
	}
	if left.text != nil || right.text != nil {
		if left.text == nil || right.text == nil || op == tokenPlus || op == tokenMinus {
			return lowered{}, errors.New("incompatible string operands")
		}
		return lowered{integer: binaryOperation(c, name, left.text, right.text, func(_ *EvaluationContext, a, b string) int64 {
			return compare(op, cmp.Compare(a, b))
		})}, nil
	}
	if left.double != nil || right.double != nil {
		lhs, rhs := left.asDouble(), right.asDouble()
		switch op {
		case tokenPlus:
			return lowered{double: binaryOperation(c, name, lhs, rhs, func(_ *EvaluationContext, a, b float64) float64 { return a + b })}, nil
		case tokenMinus:
			return lowered{double: binaryOperation(c, name, lhs, rhs, func(_ *EvaluationContext, a, b float64) float64 { return a - b })}, nil
		default:
			return lowered{integer: binaryOperation(c, name, lhs, rhs, func(_ *EvaluationContext, a, b float64) int64 {
				if math.IsNaN(a) || math.IsNaN(b) {
					return condition(op == tokenNE)
				}
				return compare(op, cmp.Compare(a, b))
			})}, nil
		}
	}
	return lowered{integer: binaryOperation(c, name, left.integer, right.integer, func(context *EvaluationContext, a, b int64) int64 {
		switch op {
		case tokenPlus:
			if b > 0 && a > math.MaxInt64-b || b < 0 && a < math.MinInt64-b {
				context.fail("integer addition overflow")
				return 0
			}
			return a + b
		case tokenMinus:
			if b > 0 && a < math.MinInt64+b || b < 0 && a > math.MaxInt64+b {
				context.fail("integer subtraction overflow")
				return 0
			}
			return a - b
		default:
			return compare(op, cmp.Compare(a, b))
		}
	})}, nil
}
