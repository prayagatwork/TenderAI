import {
  toExactHttpsOrigin,
  toSafeDataUrl,
  toSafeHexColor,
  toSafeUrl,
  validateMemorySessionToken
} from "../src/security";

describe("widget URL safety", () => {
  it("accepts HTTPS and local development URLs", () => {
    expect(toSafeUrl("https://partner.example/report/1")).toBe("https://partner.example/report/1");
    expect(toSafeUrl("http://localhost:8000/report/1")).toBe("http://localhost:8000/report/1");
  });

  it("rejects executable and insecure remote URLs", () => {
    expect(toSafeUrl("javascript:alert(1)")).toBeUndefined();
    expect(toSafeUrl("data:text/html,hello")).toBeUndefined();
    expect(toSafeUrl("http://partner.example/report/1")).toBeUndefined();
    expect(toSafeUrl("https://user:password@partner.example/report/1")).toBeUndefined();
  });

  it("rejects credentials in browser data URLs", () => {
    expect(toSafeDataUrl("https://partner.example/report?id=1&api_key=secret")).toBeUndefined();
    expect(toSafeDataUrl("https://partner.example/report?id=1&token=secret")).toBeUndefined();
    expect(toSafeDataUrl("https://partner.example/report?id=1")).toBe(
      "https://partner.example/report?id=1"
    );
  });

  it("only accepts hex theme colors", () => {
    expect(toSafeHexColor("#4f46e5")).toBe("#4f46e5");
    expect(toSafeHexColor("url(https://tracker.example/pixel)")).toBeUndefined();
  });

  it("accepts only exact HTTPS API origins", () => {
    expect(toExactHttpsOrigin("https://api.example:443/")).toBe("https://api.example");
    expect(toExactHttpsOrigin("http://api.example")).toBeUndefined();
    expect(toExactHttpsOrigin("https://api.example/v1")).toBeUndefined();
    expect(toExactHttpsOrigin("https://api.example?tenant=1")).toBeUndefined();
    expect(toExactHttpsOrigin("https://user@api.example")).toBeUndefined();
  });

  it("accepts bounded visible-ASCII session tokens only", () => {
    expect(validateMemorySessionToken("header.payload.signature")).toBe("header.payload.signature");
    expect(validateMemorySessionToken("short")).toBeUndefined();
    expect(validateMemorySessionToken("header payload signature")).toBeUndefined();
    expect(validateMemorySessionToken(`valid-token-${"x".repeat(8200)}`)).toBeUndefined();
  });
});
