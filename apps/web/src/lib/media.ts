/**
 * Where the hero video and its poster are served from. Locally they sit in public/media (which
 * git ignores); a deployed build sets both to a CDN such as Cloudinary. Next fixes these values
 * when the app is built, so set them in the build environment, not at run time.
 *
 * The video must be the uploaded file as-is (no Cloudinary transformations like q_auto in the
 * URL): scroll-scrubbing relies on its keyframe every 4 frames, which re-encoding drops.
 */
export const HERO_VIDEO_URL = process.env.NEXT_PUBLIC_HERO_VIDEO_URL || "/media/hero-scrub.mp4";
export const HERO_POSTER_URL = process.env.NEXT_PUBLIC_HERO_POSTER_URL || "/media/hero-scrub-poster.jpg";
