package expr

import (
	"fmt"
	"maps"
	"slices"
)

// LoadError identifies the first rule that failed to compile.
type LoadError struct {
	RuleName string
	Cause    error
}

func (e *LoadError) Error() string { return fmt.Sprintf("rule %q: %v", e.RuleName, e.Cause) }
func (e *LoadError) Unwrap() error { return e.Cause }

type rule struct {
	name    string
	program program
}

// Calculator owns an immutable ruleset compiled once by NewCalculator.
type Calculator struct {
	rules       []rule
	slotSizes   [kindCount]int
	opSlots     int
	traceBudget int
}

// CalculatorOptions selects optional features once at rule load time.
type CalculatorOptions struct {
	Trace       bool // Capture traces in the context. Traces can expose input values.
	TraceBudget int  // Maximum retained trace bytes; zero selects 64 KiB.
}

// NewCalculator compiles every definition before publishing the ruleset.
func NewCalculator(definitions map[string]string) (*Calculator, error) {
	return loadCalculator(definitions, compiler{})
}

// NewCalculatorWithOptions compiles a ruleset with the given options.
func NewCalculatorWithOptions(definitions map[string]string, options CalculatorOptions) (*Calculator, error) {
	return loadCalculator(definitions, compiler{options: options})
}

func loadCalculator(definitions map[string]string, compiler compiler) (*Calculator, error) {
	rules := make([]rule, 0, len(definitions))
	for _, name := range slices.Sorted(maps.Keys(definitions)) {
		source := definitions[name]
		p, err := compiler.compile(source)
		if err != nil {
			return nil, &LoadError{RuleName: name, Cause: err}
		}
		if compiler.options.Trace {
			p.entry = traceRule(name, source, p.entry)
		}
		rules = append(rules, rule{name: name, program: p})
	}
	calculator := &Calculator{rules: rules, opSlots: len(compiler.opSlots)}
	if compiler.options.Trace {
		calculator.traceBudget = compiler.options.TraceBudget
		if calculator.traceBudget == 0 {
			calculator.traceBudget = 64 << 10
		}
	}
	if !compiler.bypassTyped {
		calculator.slotSizes = compiler.layout.sizes()
	}
	return calculator, nil
}

// Process returns matching names in lexicographic order.
func (c *Calculator) Process(params UserParams) ([]string, error) {
	return c.ProcessWithContext(params, new(EvaluationContext))
}

// ProcessWithContext runs a new batch with a caller-owned context. The
// context must be non-nil and must not be shared by concurrent calls.
func (c *Calculator) ProcessWithContext(params UserParams, context *EvaluationContext) ([]string, error) {
	c.prepare(context)
	return c.evaluatePrepared(params, context)
}

func (c *Calculator) prepare(context *EvaluationContext) {
	context.prepare(c.slotSizes, c.opSlots)
	context.traceRemaining = c.traceBudget
}

// Repeated sweeps of a prepared context require the same ruleset and inputs.
func (c *Calculator) evaluatePrepared(params UserParams, context *EvaluationContext) ([]string, error) {
	context.params = params
	defer func() { context.params = nil }()
	context.diagnostic = ""
	// There is at most one match per rule. Write into the fresh full-sized
	// backing array, then return only the prefix containing matches.
	matches := make([]string, len(c.rules))
	count := 0
	for _, rule := range c.rules {
		result := rule.program.entry(context)
		if context.diagnostic != "" {
			return nil, &EvaluationError{RuleName: rule.name, Diagnostic: context.diagnostic}
		}
		if result != 0 {
			matches[count] = rule.name
			count++
		}
	}
	return matches[:count], nil
}
