import { describe, expect, it } from 'vitest'

import { youtubeId } from './promoVideo'

describe('youtubeId', () => {
  it.each([
    'https://youtu.be/Wb8Tq_HD4E8',
    'https://www.youtube.com/watch?v=Wb8Tq_HD4E8&t=10',
    'https://m.youtube.com/watch?feature=share&v=Wb8Tq_HD4E8',
    'https://youtube.com/shorts/Wb8Tq_HD4E8',
  ])('reads the video from %s', (link) => {
    expect(youtubeId(link)).toBe('Wb8Tq_HD4E8')
  })

  it.each([
    '',
    'https://example.com/watch?v=Wb8Tq_HD4E8',
    'https://www.youtube.com/@marvel',
    'https://youtu.be/short',
  ])('refuses %s', (link) => {
    expect(youtubeId(link)).toBeNull()
  })
})
