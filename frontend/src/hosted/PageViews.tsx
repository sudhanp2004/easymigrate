import { useEffect, useRef } from "react";
import { useLocation } from "react-router-dom";
import { api } from "../api/client";

const APP_PAGES = new Set([
  "connect",
  "scan",
  "review",
  "decisions",
  "finish",
  "download",
  "transfer",
  "migrations",
  "report",
]);
const SITE_PAGES: Record<string, string> = {
  "/": "home",
  "/guide": "guide",
  "/privacy": "privacy",
};

/** The page name the server understands, or null for anything else (the admin page, 404s). */
export function pageName(pathname: string): string | null {
  const known = SITE_PAGES[pathname];
  if (known) return known;
  const [, area, step] = pathname.split("/");
  return area === "app" && step && APP_PAGES.has(step) ? step : null;
}

/** Where this visit came from, read once: the site that linked here (host only) and the
 * `?utm_source=` / `?ref=` tag on the link, if any. Never the full address. */
function origin(search: string): { referrer?: string; source?: string } {
  const params = new URLSearchParams(search);
  const source = params.get("utm_source") ?? params.get("ref") ?? undefined;
  let referrer: string | undefined;
  try {
    const host = document.referrer ? new URL(document.referrer).hostname : "";
    referrer = host && host !== window.location.hostname ? host : undefined;
  } catch {
    referrer = undefined;
  }
  return { referrer, source };
}

/** Tells the site which pages are visited, so its owner can see how it is used. Sends the page
 * name only; a failure is ignored. Renders nothing. */
export function PageViews() {
  const { pathname, search } = useLocation();
  const first = useRef(true);
  useEffect(() => {
    const page = pageName(pathname);
    if (!page) return;
    const where = first.current ? origin(search) : {};
    first.current = false;
    api("/api/track", {
      method: "POST",
      body: JSON.stringify({ page, ...where }),
    }).catch(() => undefined);
  }, [pathname, search]);
  return null;
}
