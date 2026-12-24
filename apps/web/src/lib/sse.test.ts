import { describe, expect, it } from "vitest";
import { SSEParser } from "./sse";

describe("SSEParser", () => {
  it("parses events split across chunks", () => {
    const parser = new SSEParser();
    expect(parser.push('event: sql\ndata: {"sql":"SEL')).toEqual([]);
    expect(parser.push('ECT 1"}\n\nevent: text\r\ndata: {"delta":"hi"}\r\n\r\n')).toEqual([
      { event: "sql", data: '{"sql":"SELECT 1"}', id: undefined },
      { event: "text", data: '{"delta":"hi"}', id: undefined },
    ]);
  });

  it("keeps ids, joins multi-line data and skips comments", () => {
    const parser = new SSEParser();
    expect(parser.push(": keepalive\n\nid: 7\nevent: progress\ndata: a\ndata: b\n\n")).toEqual([
      { event: "progress", data: "a\nb", id: "7" },
    ]);
  });
});
