"use client";

// three.js is large: every scene loads on demand, after the page itself, and never on the server.
import dynamic from "next/dynamic";

export const Embedding = dynamic(() => import("./scenes/embedding"), { ssr: false });
export const Network = dynamic(() => import("./scenes/network"), { ssr: false });
export const DotColumns = dynamic(() => import("./scenes/dot-columns"), { ssr: false });
export const Flow = dynamic(() => import("./scenes/flow"), { ssr: false });
export const TrendScan = dynamic(() => import("./scenes/trend-scan"), { ssr: false });
export type { Bar } from "./scenes/dot-columns";
