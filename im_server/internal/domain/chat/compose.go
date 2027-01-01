package chat

import (
	"regexp"
	"slices"
	"strings"

	"agenthub/internal/domain"
)

// 这里把智能体写的文字和它创建的产物排成消息的内容。智能体用 {{artifact:编号}} 表示产物放在哪里。

// references 找出引用，以及不处理的代码片段。模型有时会把引用写成代码，编号存在时同样处理。
var references = regexp.MustCompile("`?\\{\\{\\s*artifact:\\s*([\\w-]+)\\s*\\}\\}`?|`[^`]*`")

// Composed 是排好的内容。Parts 是文字和引用了的产物，Rest 是没有引用的产物。
type Composed struct {
	Parts []Part
	Rest  []Part
}

// Compose 把文字里的引用换成产物。同一个产物只放一次，再次引用时显示标题；找不到的引用去掉。
// 不要求任务已经结束，运行中的消息可以传入到目前为止的产物。产物插件关闭时只去掉引用。
func (s *MessageService) Compose(text string, artifacts []domain.Artifact) Composed {
	parts, refs := s.artifactParts(artifacts)
	c := composer{parts: parts, refs: refs, placed: make([]bool, len(parts))}
	for line := range strings.Lines(text) {
		c.add(strings.TrimRight(line, "\r\n"))
	}
	c.flush()
	c.closeText()
	result := Composed{Parts: c.out}
	for i, part := range parts {
		if !c.placed[i] {
			result.Rest = append(result.Rest, part)
		}
	}
	return result
}

// composer 逐行处理文字。
type composer struct {
	parts  []Part
	refs   map[string]int // 产物编号 -> parts 里的位置
	placed []bool

	out     []Part
	lines   []string
	waiting []int  // 写在句子或表格里的引用，等这一段结束再放产物，不打断排版
	fence   string // 所在代码块的开始标记，不在代码块里时为空
	indent  int    // 产物写在列表里时，后面的文字要去掉的缩进，否则会变成代码块
}

func (c *composer) add(line string) {
	trimmed := strings.TrimSpace(line)
	if c.inCode(trimmed) {
		c.lines = append(c.lines, line)
		return
	}
	if trimmed == "" {
		c.flush()
		c.lines = append(c.lines, line)
		return
	}
	margin := len(line) - len(strings.TrimLeft(line, " "))
	if margin < c.indent {
		c.indent = 0
	}
	line = line[c.indent:]
	found := references.FindAllStringSubmatch(trimmed, -1)
	if len(found) > 0 && strings.TrimSpace(references.ReplaceAllString(trimmed, "")) == "" && !slices.ContainsFunc(found, c.code) {
		c.place(found, margin)
		return
	}
	c.lines = append(c.lines, references.ReplaceAllStringFunc(line, c.inline))
}

// code 判断匹配到的是不是要保持原样的代码片段。
func (c *composer) code(found []string) bool {
	_, known := c.refs[found[1]]
	return !known && strings.HasPrefix(found[0], "`")
}

// place 处理只有引用的一行。已经放过的产物写标题。
func (c *composer) place(found [][]string, margin int) {
	c.flush()
	var titles []string
	for _, one := range found {
		index, known := c.refs[one[1]]
		switch {
		case !known:
		case c.placed[index]:
			titles = append(titles, c.title(index))
		default:
			c.put(index)
			c.indent = margin
		}
	}
	if len(titles) > 0 {
		c.lines = append(c.lines, strings.Join(titles, "、"))
	}
}

// inline 把句子里的引用换成标题，代码片段保持原样。
func (c *composer) inline(match string) string {
	found := references.FindStringSubmatch(match)
	if c.code(found) {
		return match
	}
	index, known := c.refs[found[1]]
	if !known {
		return ""
	}
	if !c.placed[index] {
		c.placed[index] = true
		c.waiting = append(c.waiting, index)
	}
	return c.title(index)
}

func (c *composer) title(index int) string {
	if title := c.parts[index].Title; title != "" {
		return title
	}
	return "产物"
}

// flush 在一段文字结束后放上句子里引用过的产物。
func (c *composer) flush() {
	for _, index := range c.waiting {
		c.put(index)
	}
	c.waiting = nil
}

func (c *composer) put(index int) {
	c.closeText()
	c.out = append(c.out, c.parts[index])
	c.placed[index] = true
}

func (c *composer) closeText() {
	// 只去掉空行，第一行的缩进有含义。
	text := strings.TrimRight(strings.TrimLeft(strings.Join(c.lines, "\n"), "\n"), " \t\n")
	c.lines = nil
	if strings.TrimSpace(text) != "" {
		c.out = append(c.out, Part{Type: PartText, Text: text})
	}
}

// inCode 判断这一行是否属于代码块，包括开始和结束的标记。
func (c *composer) inCode(trimmed string) bool {
	if c.fence != "" {
		if strings.HasPrefix(trimmed, c.fence) && strings.Trim(trimmed, c.fence[:1]) == "" {
			c.fence = ""
		}
		return true
	}
	for _, mark := range []string{"`", "~"} {
		if size := len(trimmed) - len(strings.TrimLeft(trimmed, mark)); size >= 3 && !strings.Contains(trimmed[size:], "`") {
			c.fence = trimmed[:size]
			return true
		}
	}
	return false
}
