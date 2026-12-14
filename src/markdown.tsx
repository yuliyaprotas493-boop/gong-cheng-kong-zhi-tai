import { useMemo, type ReactNode } from "react";

// ChatGPT-style message prose, shared by the console's message rows and
// the transplanted dsh-context rich text (host-primitives MarkdownText).
// A small safe renderer (React nodes only, no HTML injection) covering
// what the comms stream actually contains: headings, bold/italic,
// inline code, fenced code, lists, blockquotes, rules, pipe tables,
// http links. Parameters follow the assistant-ui minimal thread
// template (MIT) — ChatGPT itself is closed-source, so its layout is
// matched, not copied. See theme.css .msg-prose for the type scale
// (16px / 1.625, paragraphs 12px apart).

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const pattern =
    /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(__[^_\n]+__)|(\*[^*\n]+\*)|(\[[^\]\n]+\]\(https?:\/\/[^)\s]+\))/g;
  let last = 0;
  let i = 0;
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0;
    if (start > last) parts.push(text.slice(last, start));
    const token = match[0];
    const key = `${keyPrefix}-${i++}`;
    if (token.startsWith("`")) {
      parts.push(<code key={key}>{token.slice(1, -1)}</code>);
    } else if (token.startsWith("**") || token.startsWith("__")) {
      parts.push(<strong key={key}>{renderInline(token.slice(2, -2), key)}</strong>);
    } else if (token.startsWith("[")) {
      const split = token.indexOf("](");
      parts.push(
        <a key={key} href={token.slice(split + 2, -1)} target="_blank" rel="noreferrer">
          {token.slice(1, split)}
        </a>,
      );
    } else {
      parts.push(<em key={key}>{token.slice(1, -1)}</em>);
    }
    last = start + token.length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export function MarkdownText({ text, dim }: { text: string; dim?: boolean }) {
  const blocks = useMemo(() => {
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    const out: ReactNode[] = [];
    let i = 0;
    let key = 0;
    const isTableRow = (line: string) => /^\s*\|.*\|\s*$/.test(line);
    const isTableSep = (line: string) => /^\s*\|?[\s:|-]+\|?\s*$/.test(line) && line.includes("-");
    const cells = (line: string) =>
      line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
    while (i < lines.length) {
      const line = lines[i] ?? "";
      if (!line.trim()) {
        i++;
        continue;
      }
      if (/^\s*```/.test(line)) {
        const buf: string[] = [];
        i++;
        while (i < lines.length && !/^\s*```/.test(lines[i] ?? "")) {
          buf.push(lines[i] ?? "");
          i++;
        }
        i++;
        out.push(
          <pre key={key++}>
            <code>{buf.join("\n")}</code>
          </pre>,
        );
        continue;
      }
      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        const Tag = (heading[1] ?? "").length <= 2 ? "h3" : "h4";
        out.push(<Tag key={key++}>{renderInline(heading[2] ?? "", `h${key}`)}</Tag>);
        i++;
        continue;
      }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
        out.push(<hr key={key++} />);
        i++;
        continue;
      }
      if (isTableRow(line) && isTableSep(lines[i + 1] ?? "")) {
        const head = cells(line);
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length && isTableRow(lines[i] ?? "")) {
          rows.push(cells(lines[i] ?? ""));
          i++;
        }
        out.push(
          <div key={key++} className="md-table-wrap thin-scroll">
            <table>
              <thead>
                <tr>
                  {head.map((c, j) => (
                    <th key={j}>{renderInline(c, `th${key}-${j}`)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((row, r) => (
                  <tr key={r}>
                    {row.map((c, j) => (
                      <td key={j}>{renderInline(c, `td${key}-${r}-${j}`)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>,
        );
        continue;
      }
      if (/^\s*>\s?/.test(line)) {
        const buf: string[] = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i] ?? "")) {
          buf.push((lines[i] ?? "").replace(/^\s*>\s?/, ""));
          i++;
        }
        out.push(
          <blockquote key={key++}>
            <MarkdownText text={buf.join("\n")} dim={dim} />
          </blockquote>,
        );
        continue;
      }
      const listMatch = line.match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
      if (listMatch) {
        const ordered = /\d/.test(listMatch[2] ?? "");
        const items: { indent: number; text: string }[] = [];
        while (i < lines.length) {
          const m = (lines[i] ?? "").match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
          if (!m || /\d/.test(m[2] ?? "") !== ordered) break;
          items.push({ indent: (m[1] ?? "").length, text: m[3] ?? "" });
          i++;
        }
        const ListTag = ordered ? "ol" : "ul";
        out.push(
          <ListTag key={key++}>
            {items.map((item, j) => (
              <li
                key={j}
                style={item.indent >= 2 ? { marginLeft: Math.min(40, item.indent * 8) } : undefined}
              >
                {renderInline(item.text, `li${key}-${j}`)}
              </li>
            ))}
          </ListTag>,
        );
        continue;
      }
      const buf: string[] = [line.trim()];
      i++;
      while (i < lines.length) {
        const next = lines[i] ?? "";
        if (
          !next.trim() ||
          /^\s*```/.test(next) ||
          /^#{1,6}\s+/.test(next) ||
          /^\s*>\s?/.test(next) ||
          /^(\s*)([-*+]|\d+[.)])\s+/.test(next) ||
          (isTableRow(next) && isTableSep(lines[i + 1] ?? ""))
        ) {
          break;
        }
        buf.push(next.trim());
        i++;
      }
      out.push(
        <p key={key++}>
          {buf.map((part, j) => (
            <span key={j}>
              {j > 0 && <br />}
              {renderInline(part, `p${key}-${j}`)}
            </span>
          ))}
        </p>,
      );
    }
    return out;
  }, [text, dim]);
  return <div className={`msg-prose min-w-0 ${dim ? "msg-prose-dim" : ""}`}>{blocks}</div>;
}
