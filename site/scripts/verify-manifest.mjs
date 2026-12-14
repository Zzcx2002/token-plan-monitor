import { readFile } from 'node:fs/promises';

const fail = (message) => { throw new Error(message); };
const release = JSON.parse(await readFile(new URL('../src/data/release.json', import.meta.url), 'utf8'));
const initPy = await readFile(new URL('../../src/token_plan_monitor/__init__.py', import.meta.url), 'utf8');
const versionMatch = initPy.match(/__version__\s*=\s*["']([^"']+)["']/);
if (!versionMatch) fail('Could not read __version__ from src/token_plan_monitor/__init__.py.');
const expectedLatestTag = `v${versionMatch[1]}`;
const releaseOrigin = 'https://github.com/Zzcx2002/token-plan-monitor/releases/';
const validTag = (tag) => /^v\d+\.\d+\.\d+$/.test(tag);
const validDate = (value) => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value);

if (!validTag(release.latestTag)) fail('Latest tag must use vMAJOR.MINOR.PATCH.');
if (release.latestTag !== expectedLatestTag) {
  fail(`latestTag (${release.latestTag}) does not match __version__ (${expectedLatestTag}).`);
}
if (!validDate(release.verifiedAt)) fail('verifiedAt must use YYYY-MM-DD.');
for (const requiredPlatform of ['macos', 'windows']) {
  if (!(requiredPlatform in (release.platforms ?? {}))) {
    fail(`Missing required platform entry: ${requiredPlatform}.`);
  }
}

for (const [platform, data] of Object.entries(release.platforms)) {
  if (data.status === 'available') {
    for (const field of ['tag', 'version', 'publishedAt', 'releasePage', 'assetName', 'download', 'checksum', 'sha256']) {
      if (!data[field]) fail(`${platform}: available release is missing ${field}.`);
    }
    if (!validDate(data.publishedAt)) fail(`${platform}: publishedAt must use YYYY-MM-DD.`);
    if (!validTag(data.tag) || data.version !== data.tag.slice(1)) fail(`${platform}: version does not match tag.`);
    if (data.releasePage !== `${releaseOrigin}tag/${data.tag}`) fail(`${platform}: unexpected release page.`);
    const expectedDownload = `${releaseOrigin}download/${data.tag}/${data.assetName}`;
    if (data.download !== expectedDownload) fail(`${platform}: download URL must equal ${expectedDownload}.`);
    if (data.checksum !== `${expectedDownload}.sha256`) fail(`${platform}: checksum URL must equal ${expectedDownload}.sha256.`);
    if (!data.assetName.includes(data.version)) fail(`${platform}: asset does not match version.`);
    if (!/^[a-f0-9]{64}$/.test(data.sha256)) fail(`${platform}: invalid SHA-256 digest.`);
  } else if (data.status === 'unpublished') {
    for (const field of ['tag', 'version', 'publishedAt', 'releasePage', 'assetName', 'download', 'checksum', 'sha256']) {
      if (data[field]) fail(`${platform}: unpublished release must not include ${field}.`);
    }
  } else {
    fail(`${platform}: unknown release status.`);
  }
}

console.log(`Release manifest OK: ${Object.entries(release.platforms).map(([name, data]) => `${name} ${data.status === 'available' ? data.tag : 'unpublished'}`).join(', ')}.`);
