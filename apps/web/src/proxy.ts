import { NextResponse, type NextRequest } from "next/server";

// Signed-out visitors go to sign-in. The access cookie can expire while the refresh cookie
// (scoped to /api/v1/auth, so invisible here) is still valid; the sign-in page tries a
// silent refresh first and comes straight back.
export function proxy(request: NextRequest) {
  if (request.cookies.has("cbi_access")) return NextResponse.next();
  const url = new URL("/login", request.url);
  url.searchParams.set("next", request.nextUrl.pathname + request.nextUrl.search);
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/w/:path*"],
};
