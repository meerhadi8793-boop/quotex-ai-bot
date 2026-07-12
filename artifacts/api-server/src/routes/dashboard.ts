import { randomUUID } from "node:crypto";
import fs from "node:fs/promises";
import path from "node:path";
import { Router, type IRouter } from "express";
import {
  GetDashboardStatusResponse,
  GetDashboardControlsResponse,
  UpdateDashboardControlsBody,
  UpdateDashboardControlsResponse,
  AnalyzeNextCandleResponse,
  ResetDashboardControlsResponse,
} from "@workspace/api-zod";
import {
  DASHBOARD_STATE_PATH,
  USER_CONTROLS_PATH,
  BOT_DEFAULTS_PATH,
  RISK_STATE_PATH,
} from "../lib/tradingBotPaths";
import { logger } from "../lib/logger";

const router: IRouter = Router();

const HEARTBEAT_STALE_MULTIPLIER = 2;
const ANALYZE_POLL_INTERVAL_MS = 300;
const ANALYZE_TIMEOUT_MS = 15000;

interface DashboardStateFile {
  bot: {
    symbols: string[];
    timeframe: string;
    pollIntervalSeconds: number;
    startedAt: string | null;
    lastHeartbeatAt: string | null;
  };
  connections: {
    twelvedata: { connected: boolean; lastSuccessAt: string | null; lastError: string | null; lastErrorAt: string | null };
    telegram: { connected: boolean; lastSuccessAt: string | null; lastError: string | null; lastErrorAt: string | null };
  };
  pairs: Record<
    string,
    { symbol: string; timeframe: string; price: number | null; signal: "BUY" | "SELL" | "NONE"; confidence: number; reasons: string[]; updatedAt: string | null }
  >;
  history: Array<{ id: string; timestamp: string; symbol: string; timeframe: string; direction: "BUY" | "SELL"; confidence: number; reasons: string[] }>;
  stats: { totalSignals: number; todayDate: string; todaySignals: number };
}

interface RiskStateFile {
  date: string;
  wins: number;
  losses: number;
  realized_pnl: number;
}

interface UserControlsFile {
  pair: string;
  timeframe: "1min" | "3min" | "5min" | "15min";
  confidenceMin: number;
  updatedAt: string | null;
  pendingRequest: {
    id: string;
    pair: string;
    timeframe: string;
    confidenceMin: number;
    requestedAt: string;
  } | null;
  lastResult: {
    requestId: string;
    status: "ok" | "timeout" | "error";
    symbol: string;
    timeframe: string;
    price: number | null;
    signal: "BUY" | "SELL" | "NONE" | null;
    confidence: number | null;
    reasons: string[];
    message: string | null;
    timestamp: string | null;
  } | null;
}

interface BotDefaultsFile {
  pair: string;
  timeframe: "1min" | "3min" | "5min" | "15min";
  confidenceMin: number;
}

async function readJson<T>(filePath: string): Promise<T | null> {
  try {
    const raw = await fs.readFile(filePath, "utf-8");
    return JSON.parse(raw) as T;
  } catch (err) {
    const nodeErr = err as NodeJS.ErrnoException;
    if (nodeErr.code !== "ENOENT") {
      logger.warn({ err, filePath }, "Failed to read/parse trading bot state file");
    }
    return null;
  }
}

async function writeUserControls(data: UserControlsFile): Promise<void> {
  // Write atomically (temp file + rename) so concurrent readers (this route,
  // and the Python bot's poll loop) never observe a half-written file. Plain
  // writeFile is not atomic and caused "Unexpected end of JSON input" reads
  // under rapid-fire writes (e.g. dragging the confidence slider).
  const dir = path.dirname(USER_CONTROLS_PATH);
  await fs.mkdir(dir, { recursive: true });
  const tmpPath = path.join(dir, `.user_controls_${randomUUID()}.tmp`);
  try {
    await fs.writeFile(tmpPath, JSON.stringify(data, null, 2), "utf-8");
    await fs.rename(tmpPath, USER_CONTROLS_PATH);
  } catch (err) {
    await fs.rm(tmpPath, { force: true });
    throw err;
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

router.get("/dashboard/status", async (_req, res) => {
  const [state, risk] = await Promise.all([
    readJson<DashboardStateFile>(DASHBOARD_STATE_PATH),
    readJson<RiskStateFile>(RISK_STATE_PATH),
  ]);

  if (!state) {
    const data = GetDashboardStatusResponse.parse({
      botOnline: false,
      symbols: [],
      timeframe: "",
      pollIntervalSeconds: 0,
      startedAt: null,
      lastHeartbeatAt: null,
      twelvedata: { connected: false, lastSuccessAt: null, lastError: null, lastErrorAt: null },
      telegram: { connected: false, lastSuccessAt: null, lastError: null, lastErrorAt: null },
      pairs: [],
      history: [],
      stats: { totalSignals: 0, todaySignals: 0, todayWins: 0, todayLosses: 0, winRate: 0, realizedPnl: 0 },
    });
    res.json(data);
    return;
  }

  let botOnline = false;
  if (state.bot.lastHeartbeatAt && state.bot.pollIntervalSeconds > 0) {
    const lastHeartbeatMs = new Date(state.bot.lastHeartbeatAt).getTime();
    const staleAfterMs = state.bot.pollIntervalSeconds * HEARTBEAT_STALE_MULTIPLIER * 1000;
    botOnline = Date.now() - lastHeartbeatMs < staleAfterMs;
  }

  const wins = risk?.wins ?? 0;
  const losses = risk?.losses ?? 0;
  const totalDecided = wins + losses;
  const winRate = totalDecided > 0 ? (wins / totalDecided) * 100 : 0;

  const data = GetDashboardStatusResponse.parse({
    botOnline,
    symbols: state.bot.symbols,
    timeframe: state.bot.timeframe,
    pollIntervalSeconds: state.bot.pollIntervalSeconds,
    startedAt: state.bot.startedAt,
    lastHeartbeatAt: state.bot.lastHeartbeatAt,
    twelvedata: state.connections.twelvedata,
    telegram: state.connections.telegram,
    pairs: Object.values(state.pairs),
    history: [...state.history].reverse(),
    stats: {
      totalSignals: state.stats.totalSignals,
      todaySignals: state.stats.todaySignals,
      todayWins: wins,
      todayLosses: losses,
      winRate,
      realizedPnl: risk?.realized_pnl ?? 0,
    },
  });
  res.json(data);
});

router.get("/dashboard/controls", async (_req, res) => {
  const [controls, defaults] = await Promise.all([
    readJson<UserControlsFile>(USER_CONTROLS_PATH),
    readJson<BotDefaultsFile>(BOT_DEFAULTS_PATH),
  ]);

  if (!controls) {
    // Bot hasn't started yet (no defaults published). Fall back to a
    // reasonable placeholder so the dashboard has something to render;
    // it will pick up real defaults the moment the bot starts.
    const data = GetDashboardControlsResponse.parse({
      pair: defaults?.pair ?? "EUR/USD",
      timeframe: defaults?.timeframe ?? "5min",
      confidenceMin: defaults?.confidenceMin ?? 70,
      isDefault: true,
      updatedAt: null,
    });
    res.json(data);
    return;
  }

  const isDefault = Boolean(
    defaults &&
      defaults.pair === controls.pair &&
      defaults.timeframe === controls.timeframe &&
      defaults.confidenceMin === controls.confidenceMin,
  );

  const data = GetDashboardControlsResponse.parse({
    pair: controls.pair,
    timeframe: controls.timeframe,
    confidenceMin: controls.confidenceMin,
    isDefault,
    updatedAt: controls.updatedAt,
  });
  res.json(data);
});

router.put("/dashboard/controls", async (req, res) => {
  const parseResult = UpdateDashboardControlsBody.safeParse(req.body);
  if (!parseResult.success) {
    res.status(400).json({ error: parseResult.error.message });
    return;
  }
  const { pair, timeframe, confidenceMin } = parseResult.data;

  const existing = await readJson<UserControlsFile>(USER_CONTROLS_PATH);
  const defaults = await readJson<BotDefaultsFile>(BOT_DEFAULTS_PATH);
  const updatedAt = new Date().toISOString();

  const next: UserControlsFile = {
    pair,
    timeframe,
    confidenceMin,
    updatedAt,
    pendingRequest: existing?.pendingRequest ?? null,
    lastResult: existing?.lastResult ?? null,
  };
  await writeUserControls(next);

  const isDefault = Boolean(
    defaults && defaults.pair === pair && defaults.timeframe === timeframe && defaults.confidenceMin === confidenceMin,
  );

  const data = UpdateDashboardControlsResponse.parse({
    pair,
    timeframe,
    confidenceMin,
    isDefault,
    updatedAt,
  });
  res.json(data);
});

router.post("/dashboard/analyze", async (_req, res) => {
  const [existing, state] = await Promise.all([
    readJson<UserControlsFile>(USER_CONTROLS_PATH),
    readJson<DashboardStateFile>(DASHBOARD_STATE_PATH),
  ]);

  if (!existing) {
    const data = AnalyzeNextCandleResponse.parse({
      status: "error",
      requestId: randomUUID(),
      symbol: "",
      timeframe: "",
      price: null,
      signal: null,
      confidence: null,
      reasons: [],
      message: "The trading bot has not started yet. Start the 'Trading Signal Bot' workflow and wait for it to come online.",
      timestamp: null,
    });
    res.json(data);
    return;
  }

  // Fast-fail if bot is not sending heartbeats — avoids a guaranteed 15 s timeout
  // that confuses the user when the bot is simply offline or missing its secrets.
  let botOnline = false;
  if (state?.bot?.lastHeartbeatAt && state?.bot?.pollIntervalSeconds > 0) {
    const lastMs = new Date(state.bot.lastHeartbeatAt).getTime();
    const staleAfterMs = state.bot.pollIntervalSeconds * HEARTBEAT_STALE_MULTIPLIER * 1000;
    botOnline = Date.now() - lastMs < staleAfterMs;
  }

  if (!botOnline) {
    const data = AnalyzeNextCandleResponse.parse({
      status: "error",
      requestId: randomUUID(),
      symbol: existing.pair,
      timeframe: existing.timeframe,
      price: null,
      signal: null,
      confidence: null,
      reasons: [],
      message: "The trading bot is offline. Start the 'Trading Signal Bot' workflow (it needs TWELVEDATA_API_KEY, TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID secrets to run).",
      timestamp: null,
    });
    res.json(data);
    return;
  }

  const requestId = randomUUID();
  const pendingRequest = {
    id: requestId,
    pair: existing.pair,
    timeframe: existing.timeframe,
    confidenceMin: existing.confidenceMin,
    requestedAt: new Date().toISOString(),
  };

  await writeUserControls({ ...existing, pendingRequest });

  const deadline = Date.now() + ANALYZE_TIMEOUT_MS;
  while (Date.now() < deadline) {
    await sleep(ANALYZE_POLL_INTERVAL_MS);
    const updated = await readJson<UserControlsFile>(USER_CONTROLS_PATH);
    if (updated?.lastResult && updated.lastResult.requestId === requestId) {
      const result = updated.lastResult;
      const data = AnalyzeNextCandleResponse.parse({
        status: result.status,
        requestId,
        symbol: result.symbol,
        timeframe: result.timeframe,
        price: result.price,
        signal: result.signal,
        confidence: result.confidence,
        reasons: result.reasons,
        message: result.message,
        timestamp: result.timestamp,
      });
      res.json(data);
      return;
    }
  }

  const data = AnalyzeNextCandleResponse.parse({
    status: "timeout",
    requestId,
    symbol: existing.pair,
    timeframe: existing.timeframe,
    price: null,
    signal: null,
    confidence: null,
    reasons: [],
    message: "The bot did not respond in time. It may be offline or still starting up.",
    timestamp: null,
  });
  res.json(data);
});

router.post("/dashboard/reset", async (_req, res) => {
  const defaults = await readJson<BotDefaultsFile>(BOT_DEFAULTS_PATH);
  const existing = await readJson<UserControlsFile>(USER_CONTROLS_PATH);

  if (!defaults) {
    res.status(503).json({ error: "The trading bot has not started yet, so no defaults are available." });
    return;
  }

  const updatedAt = new Date().toISOString();
  const next: UserControlsFile = {
    pair: defaults.pair,
    timeframe: defaults.timeframe,
    confidenceMin: defaults.confidenceMin,
    updatedAt,
    pendingRequest: existing?.pendingRequest ?? null,
    lastResult: existing?.lastResult ?? null,
  };
  await writeUserControls(next);

  const data = ResetDashboardControlsResponse.parse({
    pair: defaults.pair,
    timeframe: defaults.timeframe,
    confidenceMin: defaults.confidenceMin,
    isDefault: true,
    updatedAt,
  });
  res.json(data);
});

export default router;
