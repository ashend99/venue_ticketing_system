/** The 11-character video id in a YouTube link, or null when the link is not one video. */
export function youtubeId(link: string): string | null {
  const match = link.match(
    /^https:\/\/(?:www\.|m\.)?(?:youtube\.com\/(?:watch\?(?:.*&)?v=|shorts\/|embed\/)|youtu\.be\/)([A-Za-z0-9_-]{11})(?:[?&#/]|$)/,
  )
  return match ? match[1] : null
}
