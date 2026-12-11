const fs = require('node:fs');

const envFile = process.env.GITHUB_ENV;
if (envFile) {
  const lines = [];
  if (process.env.ACTIONS_RESULTS_URL && process.env.ACTIONS_RUNTIME_TOKEN) {
    lines.push(`ACTIONS_RESULTS_URL=${process.env.ACTIONS_RESULTS_URL}`);
    lines.push(`ACTIONS_RUNTIME_TOKEN=${process.env.ACTIONS_RUNTIME_TOKEN}`);
    lines.push('ACTIONS_CACHE_SERVICE_V2=true');
  }
  if (lines.length > 0) {
    fs.appendFileSync(envFile, `${lines.join('\n')}\n`);
  }
}
