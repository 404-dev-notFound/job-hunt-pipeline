import { describe, expect, it } from "vitest";
import { greeting } from "./hello";

describe("greeting", () => {
  it("names the app and says it is local", () => {
    expect(greeting("Job Hunt Pipeline")).toBe("Job Hunt Pipeline is running on this computer only.");
  });
});
