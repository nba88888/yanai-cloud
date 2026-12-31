/**
 * 正式 API 地址校验：必须 https、必须是公网域名，禁止回环/内网/示例域名/空值。
 * 这套规则同时被 CI 使用（见 .github/workflows/mobile-build.yml 的地址闸门）。
 */
import {
  isPrivateIpv4,
  isReservedDomain,
  validateProductionApiBase,
} from "../src/api/config";

const ok = "https://ai.yanai-cloud.cn";

describe("正式 API 地址校验", () => {
  test("合法公网 HTTPS 域名通过", () => {
    expect(validateProductionApiBase(ok)).toBe(ok);
    expect(validateProductionApiBase("https://api.yanai-cloud.cn/")).toBe("https://api.yanai-cloud.cn");
  });

  const rejected: Array<[string, string, RegExp]> = [
    ["空地址", "", /未配置/],
    ["http 明文", "http://ai.yanai-cloud.cn", /https/],
    ["localhost", "https://localhost", /本机或内网/],
    ["127.0.0.1", "https://127.0.0.1:8000", /本机或内网/],
    ["10.x 内网", "https://10.1.2.3", /本机或内网/],
    ["172.16.x 内网", "https://172.20.0.9", /本机或内网/],
    ["192.168.x 内网", "https://192.168.1.10:8443", /本机或内网/],
    ["169.254 链路本地", "https://169.254.1.1", /本机或内网/],
    ["100.64 CGNAT", "https://100.100.1.1", /本机或内网/],
    ["example.com 示例域名", "https://example.com", /示例\/保留域名/],
    ["*.test 保留 TLD", "https://api.test", /示例\/保留域名/],
    ["*.invalid 保留 TLD", "https://foo.invalid", /示例\/保留域名/],
    ["*.local 内网后缀", "https://nas.local", /内网|示例/],
  ];

  test.each(rejected)("拒绝 %s", (_name, url, pattern) => {
    expect(() => validateProductionApiBase(url)).toThrow(pattern);
  });

  test("内网 IP 判定覆盖常见私网段", () => {
    for (const ip of ["10.0.0.1", "172.31.255.254", "192.168.0.1", "127.0.0.1", "169.254.0.1", "100.64.0.1"]) {
      expect(isPrivateIpv4(ip)).toBe(true);
    }
    for (const ip of ["8.8.8.8", "1.1.1.1", "203.0.113.9"]) {
      expect(isPrivateIpv4(ip)).toBe(false);
    }
  });

  test("示例域名判定", () => {
    expect(isReservedDomain("https://example.org")).toBe(true);
    expect(isReservedDomain("https://a.b.example")).toBe(true);
    expect(isReservedDomain("https://ai.yanai-cloud.cn")).toBe(false);
  });
});
