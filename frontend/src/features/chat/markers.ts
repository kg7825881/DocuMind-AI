interface Node {
  type: string
  value?: string
  children?: Node[]
  data?: { hName: string; hProperties: Record<string, string> }
}

/**
 * Turns "[S1]" in the text of an answer into an element of its own.
 *
 * Works on the parsed Markdown, so a marker inside code stays as written, and nothing the
 * model writes can produce this element in any other way.
 */
export function citationMarkers() {
  return (tree: Node) => visit(tree)
}

function visit(node: Node) {
  node.children = node.children?.flatMap((child) => {
    if (child.type === 'text') return split(child.value ?? '')
    visit(child)
    return [child]
  })
}

function split(text: string): Node[] {
  // The parentheses keep the numbers in the result, at every odd position.
  return text
    .split(/\[S(\d+)\]/)
    .map((part, index): Node =>
      index % 2 === 0
        ? { type: 'text', value: part }
        : {
            type: 'citation',
            data: { hName: 'cite', hProperties: { marker: part } },
            children: [],
          },
    )
    .filter((node) => node.type !== 'text' || node.value !== '')
}
