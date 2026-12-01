/**
 * Antigravity Alpha Stock Warroom & RPG Office — $0 Precision Cron Dispatcher
 * Platform: Cloudflare Workers Free Tier ($0/month, 100,000 req/day, exact-to-the-second Cron)
 *
 * Setup (3 minutes):
 * 1. Create a Worker in Cloudflare Dashboard -> paste this file -> Deploy.
 * 2. Settings -> Variables and Secrets -> Add Secret: `GH_PAT` (GitHub Fine-Grained PAT
 *    with `Actions: Read and write` on `alpha-stock-warroom` & `project-lifeblood-rpg-office`).
 * 3. Settings -> Trigger Events -> Add Cron Trigger: `*\/5 * * * *` (every 5 minutes).
 *
 * All times below are evaluated strictly in Taiwan Standard Time (Asia/Taipei, UTC+8).
 */

const GH_OWNER = "howardKung";
const WARROOM_REPO = "alpha-stock-warroom";
const OFFICE_REPO = "project-lifeblood-rpg-office";

const WEEKDAYS_MON_FRI = new Set(["Mon", "Tue", "Wed", "Thu", "Fri"]);
const WEEKDAYS_TUE_SAT = new Set(["Tue", "Wed", "Thu", "Fri", "Sat"]);

/**
 * Compute Taiwan Time (UTC+8) weekday, hour, and minute from a Date object.
 */
function getTaiwanClock(date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Taipei",
    weekday: "short",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).formatToParts(date);

  const map = Object.fromEntries(parts.map((p) => [p.type, p.value]));
  const hour = Number(map.hour === "24" ? "0" : map.hour);
  const minute = Number(map.minute);
  const hhmm = `${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`;
  return {
    weekday: map.weekday, // "Mon".."Sun"
    dateStr: `${map.year}-${map.month}-${map.day}`,
    hour,
    minute,
    hhmm,
    isoTw: `${map.year}-${map.month}-${map.day} ${hhmm}:${map.second} TWT`,
  };
}

/**
 * Return the list of GitHub workflow_dispatch jobs to trigger for a given Taiwan clock.
 */
export function resolveDispatches(tw) {
  const { weekday, hour, minute, hhmm } = tw;
  const jobs = [];
  const isMonFri = WEEKDAYS_MON_FRI.has(weekday);
  const isTueSat = WEEKDAYS_TUE_SAT.has(weekday);

  // 1. 台股盤前 / 盤後 ＆ 美股盤前 / 盤後（daily_nav_settlement.yml）
  if (isMonFri && hhmm === "08:15") {
    jobs.push({
      label: "TW Pre-Market Brief (08:15 TWT)",
      repo: WARROOM_REPO,
      workflow: "daily_nav_settlement.yml",
      inputs: { mode: "pre_tw", trigger_source: "external_cron" },
    });
  }
  if (isMonFri && hhmm === "13:50") {
    jobs.push({
      label: "TW Post-Market Settlement (13:50 TWT)",
      repo: WARROOM_REPO,
      workflow: "daily_nav_settlement.yml",
      inputs: { mode: "post_tw", trigger_source: "external_cron" },
    });
  }
  if (isMonFri && hhmm === "21:00") {
    jobs.push({
      label: "US Pre-Market Brief (21:00 TWT)",
      repo: WARROOM_REPO,
      workflow: "daily_nav_settlement.yml",
      inputs: { mode: "pre_us", trigger_source: "external_cron" },
    });
  }
  if (isTueSat && hhmm === "05:30") {
    jobs.push({
      label: "US Post-Market Full Settlement (05:30 TWT)",
      repo: WARROOM_REPO,
      workflow: "daily_nav_settlement.yml",
      inputs: { mode: "post_us", trigger_source: "external_cron" },
    });
  }

  // 2. 台股盤中每 20 分鐘盯盤（Mon-Fri 09:00 ~ 13:20 TWT）
  const isTwIntraday20m =
    isMonFri &&
    minute % 20 === 0 &&
    ((hour >= 9 && hour <= 12) || (hour === 13 && minute <= 20));
  if (isTwIntraday20m) {
    jobs.push({
      label: `TW Intraday 20m Radar (${hhmm} TWT)`,
      repo: WARROOM_REPO,
      workflow: "intraday_sniper_radar.yml",
      inputs: { trigger_source: "auto_20m" },
    });
  }

  // 3. 美股冬令盤中每 20 分鐘盯盤（22:30~05:00 -> 22:40, 23:00..23:40 Mon-Fri; 00:00..05:00 Tue-Sat）
  const isUsNight20m =
    isMonFri &&
    minute % 20 === 0 &&
    ((hour === 22 && minute === 40) || hour === 23);
  const isUsEarlyMorning20m =
    isTueSat &&
    minute % 20 === 0 &&
    ((hour >= 0 && hour <= 4) || (hour === 5 && minute === 0));
  if (isUsNight20m || isUsEarlyMorning20m) {
    jobs.push({
      label: `US Intraday 20m Radar (${hhmm} TWT)`,
      repo: WARROOM_REPO,
      workflow: "intraday_sniper_radar.yml",
      inputs: { trigger_source: "auto_20m" },
    });
  }

  // 4. 24/7 RPG 辦公室同步打卡（緊接 08:15 / 13:50 / 05:30 結算後 5 分鐘）
  if (isMonFri && hhmm === "08:20") {
    jobs.push({
      label: "RPG Office Morning Sync (08:20 TWT)",
      repo: OFFICE_REPO,
      workflow: "daily_office_sync.yml",
      inputs: { slot: "am", trigger_source: "external_cron" },
    });
  }
  if (isMonFri && hhmm === "13:55") {
    jobs.push({
      label: "RPG Office TW Close Sync (13:55 TWT)",
      repo: OFFICE_REPO,
      workflow: "daily_office_sync.yml",
      inputs: { slot: "tw", trigger_source: "external_cron" },
    });
  }
  if (isTueSat && hhmm === "05:35") {
    jobs.push({
      label: "RPG Office US Close Sync (05:35 TWT)",
      repo: OFFICE_REPO,
      workflow: "daily_office_sync.yml",
      inputs: { slot: "us", trigger_source: "external_cron" },
    });
  }

  return jobs;
}

async function dispatchWorkflow(env, job) {
  const url = `https://api.github.com/repos/${GH_OWNER}/${job.repo}/actions/workflows/${job.workflow}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_PAT}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "Antigravity-Alpha-Cron-Worker/1.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref: "main",
      inputs: job.inputs,
    }),
  });

  if (!resp.ok) {
    const errText = await resp.text();
    console.error(`[FAIL] ${job.label} -> HTTP ${resp.status}: ${errText}`);
    return { label: job.label, ok: false, status: resp.status, error: errText };
  }
  console.log(`[OK] Dispatched ${job.label} (${job.repo}/${job.workflow})`);
  return { label: job.label, ok: true, status: resp.status };
}

export default {
  async scheduled(controller, env, ctx) {
    const tw = getTaiwanClock(new Date(controller.scheduledTime || Date.now()));
    const jobs = resolveDispatches(tw);
    if (jobs.length === 0) {
      return;
    }
    if (!env.GH_PAT) {
      console.error("[ERROR] Missing GH_PAT secret in Cloudflare Worker environment!");
      return;
    }
    const results = await Promise.all(jobs.map((job) => dispatchWorkflow(env, job)));
    console.log(`[CRON ${tw.isoTw}] Dispatched ${results.length} job(s):`, JSON.stringify(results));
  },

  async fetch(request, env) {
    const tw = getTaiwanClock(new Date());
    const status = {
      service: "Antigravity Alpha Warroom & RPG Office Precision Cron",
      taiwanTime: `${tw.weekday} ${tw.isoTw}`,
      patConfigured: Boolean(env.GH_PAT),
      cronTriggerRequired: "*/5 * * * *",
      scheduleTWT: {
        twPreMarket: "Mon-Fri 08:15 -> daily_nav_settlement.yml (mode=pre_tw)",
        officeMorningSync: "Mon-Fri 08:20 -> daily_office_sync.yml (slot=am)",
        twIntraday20m: "Mon-Fri 09:00~13:20 every 20m -> intraday_sniper_radar.yml (auto_20m)",
        twPostMarket: "Mon-Fri 13:50 -> daily_nav_settlement.yml (mode=post_tw)",
        officeTwSync: "Mon-Fri 13:55 -> daily_office_sync.yml (slot=tw)",
        usPreMarket: "Mon-Fri 21:00 -> daily_nav_settlement.yml (mode=pre_us)",
        usIntraday20mWinter: "Mon-Fri 22:40~23:40 & Tue-Sat 00:00~05:00 every 20m -> intraday_sniper_radar.yml (auto_20m)",
        usPostMarket: "Tue-Sat 05:30 -> daily_nav_settlement.yml (mode=post_us)",
        officeUsSync: "Tue-Sat 05:35 -> daily_office_sync.yml (slot=us)",
      },
    };
    return new Response(JSON.stringify(status, null, 2), {
      headers: { "Content-Type": "application/json; charset=utf-8" },
    });
  },
};
