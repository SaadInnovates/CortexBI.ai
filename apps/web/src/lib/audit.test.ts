import { describe, expect, it } from "vitest";
import { describeEvent } from "./audit";

describe("describeEvent", () => {
  it.each([
    [{ action: "member.role_changed", details: { old: "viewer", new: "editor" } }, "changed a member’s role from viewer to editor"],
    [{ action: "member.role_changed", details: {} }, "changed a member’s role"],
    [{ action: "invitation.created", details: { email: "sam@example.com", role: "viewer" } }, "invited sam@example.com as viewer"],
    [{ action: "dataset.uploaded", details: { size_bytes: 2048 } }, "uploaded a dataset (2 KB)"],
    [{ action: "dataset.deleted", details: { name: "Sales" } }, "deleted the dataset “Sales”"],
    [{ action: "dataset.deleted", details: {} }, "deleted the dataset"],
    [{ action: "connection.created", details: {} }, "added a data source"],
    [{ action: "api_key.created", details: { role: "editor" } }, "created an API key (read and change)"],
  ])("%j", (entry, expected) => {
    expect(describeEvent(entry)).toBe(expected);
  });

  it("falls back to the action name for new kinds of event", () => {
    expect(describeEvent({ action: "report.emailed_out", details: {} })).toBe("report emailed out");
  });

  it("ignores details of the wrong type", () => {
    expect(describeEvent({ action: "invitation.withdrawn", details: { email: 42 } })).toBe(
      "withdrew the invitation for someone",
    );
  });
});
