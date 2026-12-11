const fs = require('node:fs');

const envFile = process.env.GITHUB_ENV;
if (envFile) {
  const lines = [];
  for (const key of ['ACTIONS_CACHE_URL', 'ACTIONS_RESULTS_URL', 'ACTIONS_RUNTIME_TOKEN']) {
    const val = process.env[key];
    if (val) lines.push(`${key}=${val}`);
  }
  if (lines.length > 0) {
    fs.appendFileSync(envFile, `${lines.join('\n')}\n`);
  }
}
