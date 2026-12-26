/**
 * Where the hero video and its poster are served from. Both ship in public/media; a deployed
 * build can point them at a CDN such as Cloudinary instead. Next fixes these values when the app
 * is built, so set them in the build environment, not at run time.
 *
 * A CDN URL must be the uploaded file as-is (no transformations like q_auto): scroll-scrubbing
 * relies on its keyframe every 4 frames, which re-encoding drops.
 */
export const HERO_VIDEO_URL = process.env.NEXT_PUBLIC_HERO_VIDEO_URL || "/media/hero-scrub.mp4";
export const HERO_POSTER_URL = process.env.NEXT_PUBLIC_HERO_POSTER_URL || "/media/hero-scrub-poster.jpg";
