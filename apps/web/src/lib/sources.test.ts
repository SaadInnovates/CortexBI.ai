import { describe, expect, it } from "vitest";
import {
  describeConfig,
  parseConnectionString,
  parseJsonObject,
  parsePairs,
  pairsText,
  suggestName,
  usesSecret,
} from "./sources";

describe("parseConnectionString", () => {
  it("splits a PostgreSQL address into settings and a separate password", () => {
    const parsed = parseConnectionString("postgresql://ana%40corp:s%3Acret@db.example.com:6543/sales?sslmode=require");
    expect(parsed).toEqual({
      ok: true,
      value: {
        config: { kind: "postgres", host: "db.example.com", port: 6543, database: "sales", user: "ana@corp", ssl: "require" },
        secret: "s:cret",
      },
    });
  });

  it("reads MongoDB Atlas addresses, which use TLS by default", () => {
    const parsed = parseConnectionString("mongodb+srv://reader:pw@cluster0.ab12c.mongodb.net/shop?retryWrites=true");
    expect(parsed.ok && parsed.value.config).toEqual({
      kind: "mongodb",
      host: "cluster0.ab12c.mongodb.net",
      port: 27017,
      srv: true,
      user: "reader",
      auth_source: "admin",
      tls: true,
      database: "shop",
    });
    const plain = parseConnectionString("mongodb://db.example.com:27018/?authSource=reports");
    expect(plain.ok && plain.value.config).toMatchObject({ port: 27018, user: null, auth_source: "reports", tls: false });
  });

  it("explains what it can't read", () => {
    expect(parseConnectionString("mysql://x")).toMatchObject({ ok: false });
    const several = parseConnectionString("mongodb://a.example.com:27017,b.example.com:27017/db");
    expect(several.ok).toBe(false);
    expect(!several.ok && several.error).toMatch(/several hosts/);
  });
});

describe("form helpers", () => {
  it("parses JSON objects and name=value lines with readable errors", () => {
    expect(parseJsonObject("", "filter")).toEqual({ ok: true, value: null });
    expect(parseJsonObject('{"region": "North"}', "filter")).toEqual({ ok: true, value: { region: "North" } });
    expect(parseJsonObject("[1]", "filter")).toMatchObject({ ok: false });
    expect(parseJsonObject("{oops", "filter")).toMatchObject({ ok: false });
    expect(parsePairs("limit=100\n\nstatus = paid", "parameters")).toEqual({ ok: true, value: { limit: "100", status: "paid" } });
    expect(parsePairs("limit", "parameters")).toMatchObject({ ok: false });
    expect(pairsText({ a: "1", b: "2" })).toBe("a=1\nb=2");
  });

  it("describes sources and suggests dataset names", () => {
    expect(describeConfig({ kind: "postgres", host: "db", port: 5432, database: "sales", user: "u", ssl: "prefer" })).toBe("db:5432/sales");
    expect(usesSecret({ kind: "rest", base_url: "https://x", auth: "none" })).toBe(false);
    expect(suggestName({ kind: "postgres", table: "public.order_items" })).toBe("Order items");
    expect(suggestName({ kind: "postgres", sql: "SELECT 1" })).toBe("Query result");
    expect(suggestName({ kind: "mongodb", collection: "orders" })).toBe("Orders");
    expect(suggestName({ kind: "rest", path: "/v1/invoices?page=1", method: "GET", records_path: "", next_path: "" })).toBe("Invoices");
    expect(suggestName({ kind: "rest", path: "/exports/daily-orders.json", method: "GET", records_path: "", next_path: "" })).toBe(
      "Daily orders",
    );
    expect(suggestName({ kind: "rest", path: "/", method: "GET", records_path: "", next_path: "" })).toBe("API data");
  });
});
