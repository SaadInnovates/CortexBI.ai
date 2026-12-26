/**
 * Where the hero video and its poster are served from. Both ship in public/media; a deployed
 * build can point them at a CDN such as Cloudinary instead. Next fixes these values when the app
 * is built, so set them in the build environment, not at run time.
 */
export const HERO_VIDEO_URL = process.env.NEXT_PUBLIC_HERO_VIDEO_URL || "/media/hero-loop.mp4";
export const HERO_POSTER_URL = process.env.NEXT_PUBLIC_HERO_POSTER_URL || "/media/hero-loop-poster.jpg";
