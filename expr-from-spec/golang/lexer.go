package expr

import (
	"fmt"
	"strings"
)

type tokenKind uint8

const (
	tokenEOF tokenKind = iota
	tokenInteger
	tokenMinus
	tokenIdentifier
	tokenPlus
	tokenLT
	tokenLE
	tokenGT
	tokenGE
	tokenEQ
	tokenNE
	tokenNot
	tokenOpen
	tokenClose
	tokenAnd
	tokenOr
	tokenQuestion
	tokenColon
	tokenDouble
	tokenComma
	tokenString
)

type token struct {
	kind tokenKind
	text string
	pos  int
}

type syntaxError struct {
	pos     int
	message string
}

func (e *syntaxError) Error() string {
	return fmt.Sprintf("byte %d: %s", e.pos, e.message)
}

func digit(ch byte) bool { return ch >= '0' && ch <= '9' }
func identifierStart(ch byte) bool {
	return ch == '_' || ch >= 'a' && ch <= 'z' || ch >= 'A' && ch <= 'Z'
}
func identifierPart(ch byte) bool {
	return identifierStart(ch) || digit(ch) || ch == '.' || ch == '-'
}

var punctuation = []struct {
	text string
	kind tokenKind
}{
	{"<=", tokenLE}, {">=", tokenGE}, {"==", tokenEQ}, {"!=", tokenNE}, {"≠", tokenNE},
	{"<", tokenLT}, {">", tokenGT}, {"+", tokenPlus}, {"-", tokenMinus},
	{"!", tokenNot}, {"(", tokenOpen}, {")", tokenClose},
	{"&&", tokenAnd}, {"||", tokenOr},
	{"?", tokenQuestion}, {":", tokenColon},
	{",", tokenComma},
}

func lexPunctuation(source string, pos int) (token, bool) {
	for _, op := range punctuation {
		if strings.HasPrefix(source[pos:], op.text) {
			return token{op.kind, op.text, pos}, true
		}
	}
	return token{}, false
}

func operatorText(kind tokenKind) string {
	for _, op := range punctuation {
		if op.kind == kind {
			return op.text
		}
	}
	return "?"
}

func lexString(source string, start int) (token, int, error) {
	var text strings.Builder
	for i := start + 1; i < len(source); i++ {
		ch := source[i]
		switch ch {
		case '"':
			return token{tokenString, text.String(), start}, i + 1, nil
		case '\\':
			i++
			if i == len(source) {
				return token{}, 0, &syntaxError{pos: i - 1, message: "unterminated string escape"}
			}
			switch ch = source[i]; ch {
			case '"', '\\':
			case 't':
				ch = '\t'
			case 'r':
				ch = '\r'
			case 'n':
				ch = '\n'
			default:
				return token{}, 0, &syntaxError{pos: i - 1, message: "unsupported string escape"}
			}
		}
		text.WriteByte(ch)
	}
	return token{}, 0, &syntaxError{pos: start, message: "unterminated string"}
}

func lex(source string) ([]token, error) {
	var result []token
	for i := 0; i < len(source); {
		start := i
		switch ch := source[i]; {
		case ch == ' ' || ch >= '\t' && ch <= '\r':
			i++
		case ch == '"':
			literal, next, err := lexString(source, i)
			if err != nil {
				return nil, err
			}
			result = append(result, literal)
			i = next
		case digit(ch) || ch == '.' && i+1 < len(source) && digit(source[i+1]):
			kind := tokenInteger
			for i < len(source) && digit(source[i]) {
				i++
			}
			if i < len(source) && source[i] == '.' {
				kind = tokenDouble
				i++
				for i < len(source) && digit(source[i]) {
					i++
				}
			}
			if i < len(source) && (source[i] == 'e' || source[i] == 'E') {
				kind = tokenDouble
				i++
				if i < len(source) && (source[i] == '+' || source[i] == '-') {
					i++
				}
				exponent := i
				for i < len(source) && digit(source[i]) {
					i++
				}
				if i == exponent {
					return nil, &syntaxError{pos: i, message: "expected exponent digits"}
				}
			}
			result = append(result, token{kind, source[start:i], start})
		case identifierStart(ch):
			i++
			for i < len(source) && identifierPart(source[i]) {
				i++
			}
			text := source[start:i]
			kind := tokenIdentifier
			switch text {
			case "not":
				kind = tokenNot
			case "and":
				kind = tokenAnd
			case "or":
				kind = tokenOr
			}
			result = append(result, token{kind, text, start})
		default:
			op, ok := lexPunctuation(source, start)
			if !ok {
				return nil, &syntaxError{pos: start, message: fmt.Sprintf("unexpected byte %q", ch)}
			}
			result = append(result, op)
			i += len(op.text)
		}
	}
	return append(result, token{kind: tokenEOF, pos: len(source)}), nil
}
