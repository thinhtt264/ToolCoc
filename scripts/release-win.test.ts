import { expect, test } from "bun:test";
import { releaseCreateArgs, releaseTag } from "./release-win";

test("release tag identifies the source version and exact commit", () => {
  expect(releaseTag("2.0.0", "0123456789abcdef0123456789abcdef01234567"))
    .toBe("v2.0.0-01234567");
});

test("GitHub release publishes setup and update-only installers", () => {
  expect(releaseCreateArgs("v2.0.0-01234567", "0123456789abcdef0123456789abcdef01234567"))
    .toEqual([
      "release", "create", "v2.0.0-01234567",
      "dist/GameToolSetup.exe", "dist/GameToolUpdate.exe",
      "--target", "0123456789abcdef0123456789abcdef01234567",
      "--title", "GameTool v2.0.0 (01234567)",
      "--notes-file", "changelogs/2.0.0.md",
      "--latest",
    ]);
});
