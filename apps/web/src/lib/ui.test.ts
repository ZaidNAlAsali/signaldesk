import { describe, expect, it } from "vitest";
import { formatDate, languageAttributes, priorityMeta, titleCase } from "./ui";


describe("UI formatting", () => {
  it("maps priorities to accessible labels", () => {
    expect(priorityMeta.critical.label).toBe("Critical");
    expect(priorityMeta.low.className).toContain("badge-low");
  });

  it("formats event names for audit history", () => {
    expect(titleCase("case.approved")).toBe("Case Approved");
  });

  it("returns a human-readable date", () => {
    expect(formatDate("2026-07-10T10:30:00Z")).toMatch(/Jul/);
  });

  it("derives focused direction and language metadata from generated content", () => {
    expect(languageAttributes("راجع صلاحية الوصول المؤقتة.", "en")).toEqual({ dir: "rtl", lang: "ar" });
    expect(languageAttributes("Review the temporary access.", "ar")).toEqual({ dir: "ltr", lang: "en" });
    expect(languageAttributes("123", "ar")).toEqual({ dir: "rtl", lang: "ar" });
  });
});
