/** A curve above a seat map, showing which side of the room is the front. */
export default function FrontMarker() {
  return (
    <div className="map2d-front" aria-hidden="true">
      <svg viewBox="0 0 400 24" preserveAspectRatio="none">
        <path d="M4 20 Q200 -6 396 20" />
      </svg>
      <span>Front</span>
    </div>
  )
}
