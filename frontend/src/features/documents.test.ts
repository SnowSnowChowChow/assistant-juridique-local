import { describe, expect, it } from "vitest";

import { formatFileSize, parseTemplateFields } from "./documents";

describe("document helpers", () => {
  it("formats file sizes", () => {
    expect(formatFileSize(1536)).toBe("1.5 Ko");
    expect(formatFileSize(2 * 1024 * 1024)).toBe("2.0 Mo");
  });

  it("accepts text template fields", () => {
    expect(parseTemplateFields('{"objet":"Décision"}')).toEqual({ objet: "Décision" });
  });

  it("rejects non textual template fields", () => {
    expect(() => parseTemplateFields('{"objet":42}')).toThrow(/valeur textuelle/);
  });
});
