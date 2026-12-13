package expr

type readKind uint8

const (
	integerKind readKind = iota
	doubleKind
	stringKind
	kindCount
)

type typedLayout [kindCount]map[string]int

func (layout *typedLayout) intern(name string, kind readKind) int {
	slots := layout[kind]
	if slot, ok := slots[name]; ok {
		return slot
	}
	if slots == nil {
		slots = make(map[string]int)
		layout[kind] = slots
	}
	slot := len(slots)
	slots[name] = slot
	return slot
}

func (layout *typedLayout) sizes() (sizes [kindCount]int) {
	for kind, slots := range layout {
		sizes[kind] = len(slots)
	}
	return sizes
}

type compiler struct {
	layout          typedLayout
	bypassTyped     bool
	countTypedReads bool
	bypassOperation bool
	nodes           map[structuralKey]int
	opSlots         map[int]int
	entryIdentity   int
	options         CalculatorOptions
}

func (c *compiler) resolve(value lowered) lowered {
	if value.pending != "" {
		return c.read(value.pending, integerKind)
	}
	return value
}

func (c *compiler) read(name string, kind readKind) (value lowered) {
	read := newParamRead(name)
	read.slot = c.layout.intern(name, kind)
	defer func() { value = c.identify(value, "param", name) }()
	switch kind {
	case integerKind:
		return lowered{integer: typedReader(c, read.slot, read.integer, (*EvaluationContext).integerSlot)}
	case doubleKind:
		return lowered{double: typedReader(c, read.slot, read.floating, (*EvaluationContext).doubleSlot)}
	case stringKind:
		return lowered{text: typedReader(c, read.slot, read.text, (*EvaluationContext).stringSlot)}
	default:
		panic("unhandled read kind")
	}
}
