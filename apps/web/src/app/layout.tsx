import type { Metadata, Viewport } from "next";
import { Funnel_Display, Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const sans = Geist({ subsets: ["latin"], variable: "--font-geist", display: "swap" });
const display = Funnel_Display({
  subsets: ["latin"],
  weight: ["300", "400", "600"],
  variable: "--font-funnel",
  display: "swap",
});
const mono = Geist_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-geist-mono", display: "swap" });

export const metadata: Metadata = {
  title: { default: "CortexBI", template: "%s | CortexBI" },
  description:
    "Upload business data and get findings, forecasts and answers, with the query behind every number.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#e4e4e8" },
    { media: "(prefers-color-scheme: dark)", color: "#111113" },
  ],
};

// Runs before the first paint so a saved dark theme never flashes light. Keep in step with
// THEME_KEY in components/theme-toggle.tsx.
const THEME_SCRIPT = `try{if(localStorage.getItem("cbi-theme")==="dark")document.documentElement.dataset.theme="dark"}catch(e){}`;

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${sans.variable} ${display.variable} ${mono.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="min-h-dvh bg-abyss text-frost">{children}</body>
    </html>
  );
}
