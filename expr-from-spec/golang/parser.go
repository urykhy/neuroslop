package expr

import "strconv"

type integerLiteral struct{ value int64 }
type doubleLiteral struct{ value float64 }
type stringLiteral struct{ value string }
type parameter struct{ name string }
type negation struct{ operand expression }
type conditional struct{ test, yes, no expression }
type group struct{ child expression }
type call struct {
	name string
	args []expression
}
type binary struct {
	op          tokenKind
	left, right expression
}

type expression interface{ expressionNode() }

func (integerLiteral) expressionNode() {}
func (doubleLiteral) expressionNode()  {}
func (stringLiteral) expressionNode()  {}
func (parameter) expressionNode()      {}
func (binary) expressionNode()         {}
func (negation) expressionNode()       {}
func (conditional) expressionNode()    {}
func (group) expressionNode()          {}
func (call) expressionNode()           {}

func parse(source string) (expression, error) {
	tokens, err := lex(source)
	if err != nil {
		return nil, err
	}
	p := parser{tokens: tokens}
	node, err := p.parseConditional()
	if err != nil {
		return nil, err
	}
	if tail := p.current(); tail.kind != tokenEOF {
		return nil, &syntaxError{pos: tail.pos, message: "expected end of expression"}
	}
	return node, nil
}

type parser struct {
	tokens []token
	index  int
}

func (p *parser) current() token { return p.tokens[p.index] }

func (p *parser) parseConditional() (expression, error) {
	test, err := p.parseBinary(1)
	if err != nil || p.current().kind != tokenQuestion {
		return test, err
	}
	p.index++
	yes, err := p.parseConditional()
	if err != nil {
		return nil, err
	}
	if colon := p.current(); colon.kind != tokenColon {
		return nil, &syntaxError{pos: colon.pos, message: "expected ':' in conditional"}
	}
	p.index++
	no, err := p.parseConditional()
	if err != nil {
		return nil, err
	}
	return conditional{test: test, yes: yes, no: no}, nil
}

func precedence(kind tokenKind) int {
	switch kind {
	case tokenPlus, tokenMinus:
		return 6
	case tokenLT, tokenLE, tokenGT, tokenGE:
		return 5
	case tokenEQ, tokenNE:
		return 4
	case tokenAnd:
		return 2
	case tokenOr:
		return 1
	default:
		return 0
	}
}

func (p *parser) parseBinary(minimum int) (expression, error) {
	const notPrecedence = 3
	var left expression
	var err error
	if p.current().kind == tokenNot && minimum <= notPrecedence {
		p.index++
		var operand expression
		operand, err = p.parseBinary(notPrecedence)
		left = negation{operand: operand}
	} else {
		left, err = p.primary()
	}
	if err != nil {
		return nil, err
	}
	for op := p.current().kind; precedence(op) >= minimum; op = p.current().kind {
		p.index++
		right, err := p.parseBinary(precedence(op) + 1)
		if err != nil {
			return nil, err
		}
		left = binary{op: op, left: left, right: right}
	}
	return left, nil
}

func (p *parser) primary() (expression, error) {
	if text := p.current(); text.kind == tokenString {
		p.index++
		return stringLiteral{value: runtimeString(text.text)}, nil
	}
	if p.current().kind == tokenOpen {
		p.index++
		node, err := p.parseConditional()
		if err != nil {
			return nil, err
		}
		if closer := p.current(); closer.kind != tokenClose {
			return nil, &syntaxError{pos: closer.pos, message: "expected closing parenthesis"}
		}
		p.index++
		return group{child: node}, nil
	}
	if ident := p.current(); ident.kind == tokenIdentifier {
		p.index++
		if p.current().kind == tokenOpen {
			return p.parseCall(ident.text)
		}
		if ident.text == "now" || ident.text == "current_datetime" {
			return call{name: ident.text}, nil
		}
		return parameter{name: ident.text}, nil
	}
	sign := ""
	if p.current().kind == tokenMinus {
		sign = "-"
		p.index++
	}
	literal := p.current()
	if literal.kind == tokenDouble {
		value, err := strconv.ParseFloat(sign+literal.text, 64)
		if err != nil {
			return nil, &syntaxError{pos: literal.pos, message: "invalid or out-of-range double literal"}
		}
		p.index++
		return doubleLiteral{value: value}, nil
	}
	if literal.kind != tokenInteger {
		return nil, &syntaxError{pos: literal.pos, message: "expected integer literal"}
	}
	value, err := strconv.ParseInt(sign+literal.text, 10, 64)
	if err != nil {
		return nil, &syntaxError{pos: literal.pos, message: "integer literal out of int64 range"}
	}
	p.index++
	return integerLiteral{value: value}, nil
}

func (p *parser) parseCall(name string) (expression, error) {
	p.index++
	node := call{name: name}
	if p.current().kind != tokenClose {
		for {
			arg, err := p.parseConditional()
			if err != nil {
				return nil, err
			}
			node.args = append(node.args, arg)
			if p.current().kind != tokenComma {
				break
			}
			p.index++
		}
	}
	if closer := p.current(); closer.kind != tokenClose {
		return nil, &syntaxError{pos: closer.pos, message: "expected closing parenthesis in call"}
	}
	p.index++
	return node, nil
}
