import path from "node:path";
import { fileURLToPath } from "node:url";

// Resolves paths into trading-bot/data relative to this file's actual
// on-disk location (works whether running from src via tsx or from the
// bundled dist/index.mjs — both live 3 levels under the repo root).
const moduleDir = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(moduleDir, "../../../..");
export const TRADING_BOT_DATA_DIR = path.resolve(REPO_ROOT, "trading-bot/data");
export const TRADING_BOT_ROOT_DIR = path.resolve(REPO_ROOT, "trading-bot");

export const DASHBOARD_STATE_PATH = path.join(TRADING_BOT_DATA_DIR, "dashboard_state.json");
export const USER_CONTROLS_PATH = path.join(TRADING_BOT_DATA_DIR, "user_controls.json");
export const BOT_DEFAULTS_PATH = path.join(TRADING_BOT_DATA_DIR, "bot_defaults.json");
export const RISK_STATE_PATH = path.join(TRADING_BOT_ROOT_DIR, "state.json");
