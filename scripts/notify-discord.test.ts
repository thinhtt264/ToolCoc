import { expect, test } from "bun:test";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { readChangelog } from "./changelog";
import { discordPayload, notifyRelease } from "./notify-discord";

test("only a nonempty changelog for the package version is valid", () => {
  const root = mkdtempSync(join(tmpdir(), "gametool-"));
  try {
    mkdirSync(join(root, "changelogs"));
    writeFileSync(join(root, "package.json"), '{"version":"1.2.3"}');
    writeFileSync(join(root, "changelogs/1.2.2.md"), "old");
    expect(() => readChangelog(root)).toThrow("1.2.3.md");
    writeFileSync(join(root, "changelogs/1.2.3.md"), " \n");
    expect(() => readChangelog(root)).toThrow("1.2.3.md");
    writeFileSync(join(root, "changelogs/1.2.3.md"), "## Sửa lỗi\r\n- Thử Lại\r\n");
    expect(readChangelog(root)).toEqual({ version: "1.2.3", notes: "## Sửa lỗi\n- Thử Lại" });
  } finally {
    rmSync(root, { recursive: true });
  }
});

test("the first 2.x announcement points users to the standalone installer", () => {
  const message = discordPayload("2.0.0", "Cập nhật", "https://example.org/release");
  expect(message.embeds[0].footer.text).toContain("GameToolSetup.exe");
});

test("Discord shows Vietnamese notes, suppresses pings and links to the full release", () => {
  const message = discordPayload("1.3.3", "## Sửa lỗi\n- Thử Lại @everyone", "https://example.org/release");
  expect(message.allowed_mentions.parse).toEqual([]);
  expect(message.embeds[0].title).toContain("v1.3.3");
  expect(message.embeds[0].description).toContain("**Sửa lỗi**\n- Thử Lại");
  expect(message.embeds[0].url).toBe("https://example.org/release");
  const long = discordPayload("1.3.3", "- Một\n" + "😀".repeat(3000), "https://example.org/release");
  expect(long.embeds[0].description.length).toBeLessThanOrEqual(4096);
  expect(long.embeds[0].description).toContain("https://example.org/release");
});

function fixture(status = 200, webhook = "https://discord.com/api/webhooks/111/secret") {
  const release = {
    body: "Windows installer for commit abc.",
    url: "https://example.org/release",
    targetCommitish: "abc",
  };
  const requests: Request[] = [];
  const send = async (request: Request) => {
    requests.push(request);
    return status === 204 ? new Response(null, { status }) : Response.json({ id: "12345" }, { status });
  };
  const run = () => notifyRelease({
    version: "1.3.3", notes: "- Thử Lại", sha: "abc", release,
    webhook,
    save: body => { release.body = body; }, send,
  });
  return { run, release, requests };
}

test("a missing or malformed webhook never modifies GitHub or sends a request", async () => {
  for (const webhook of ["", "https://example.org/api/webhooks/111/secret"]) {
    const { run, release, requests } = fixture(200, webhook);
    const original = release.body;
    await expect(run()).rejects.toThrow("DISCORD_WEBHOOK_URL");
    expect(requests).toHaveLength(0);
    expect(release.body).toBe(original);
  }
});

test("records the Discord response on the canonical release and skips reruns", async () => {
  const { run, release, requests } = fixture();
  await run();
  await run();
  expect(requests).toHaveLength(1);
  expect(new URL(requests[0].url).searchParams.get("wait")).toBe("true");
  expect(requests[0].method).toBe("POST");
  expect((await requests[0].json()).embeds[0].description).toContain("Thử Lại");
  expect(release.body).toContain("- Thử Lại");
  expect(release.body).toContain("12345");
});

test("never posts for a mismatched release or an unconfirmed previous send", async () => {
  const { run, release, requests } = fixture();
  release.targetCommitish = "def";
  await expect(run()).rejects.toThrow();
  release.targetCommitish = "abc";
  release.body = "- Thử Lại\n\n<!-- discord:pending -->";
  await expect(run()).rejects.toThrow();
  expect(requests).toHaveLength(0);
});

test("a rejected webhook leaves existing release notes intact and allows retry", async () => {
  const { run, release, requests } = fixture(429);
  release.body = "Edited by maintainer";
  await expect(run()).rejects.toThrow("429");
  expect(release.body).toBe("Edited by maintainer");
  await expect(run()).rejects.toThrow("429");
  expect(requests).toHaveLength(2);
});

test("a missing message ID or ambiguous server error does not trigger a second post", async () => {
  for (const status of [204, 502]) {
    const { run, requests } = fixture(status);
    await expect(run()).rejects.toThrow(status === 204 ? "message ID" : "502");
    await expect(run()).rejects.toThrow("pending");
    expect(requests).toHaveLength(1);
  }
});
