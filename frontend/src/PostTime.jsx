const createdAtFormat = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
  timeZone: 'Asia/Kolkata',
})

export default function PostTime({ value }) {
  if (!value) return null
  // SQLite returns UTC timestamps without an offset.
  const date = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value) ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return null
  return <time dateTime={date.toISOString()}>{createdAtFormat.format(date)} IST</time>
}

