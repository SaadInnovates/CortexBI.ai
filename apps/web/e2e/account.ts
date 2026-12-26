import { readFileSync } from "node:fs";
import path from "node:path";

/** The account auth.setup.ts signs up for this run, shared by the other tests. */
export type Account = { email: string; password: string; workspace: string };

export const AUTH_DIR = path.join(__dirname, ".auth");
export const STATE_FILE = path.join(AUTH_DIR, "state.json");
export const ACCOUNT_FILE = path.join(AUTH_DIR, "account.json");
export const SAMPLE_CSV = path.join(__dirname, "fixtures", "sample_sales.csv");

export const account = (): Account => JSON.parse(readFileSync(ACCOUNT_FILE, "utf8")) as Account;
