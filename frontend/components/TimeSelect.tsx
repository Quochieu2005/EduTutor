"use client";

import type { SelectHTMLAttributes } from "react";

const QUARTER_HOURS = Array.from({ length: 96 }, (_, index) =>
  `${String(Math.floor(index / 4)).padStart(2, "0")}:${String((index % 4) * 15).padStart(2, "0")}`,
);

/**
 * A 24-hour time picker. The native time input follows the browser's language
 * and shows AM/PM on English browsers, so the choices are listed here instead.
 */
export function TimeSelect({ value, min = "00:00", max = "23:59", after = "", ...props }: Omit<SelectHTMLAttributes<HTMLSelectElement>, "value"> & {
  value: string;
  min?: string;
  max?: string;
  after?: string;
}) {
  const times = QUARTER_HOURS.filter((time) => time >= min && time <= max && time > after);
  // Keep showing a saved value that is off the list, or the browser would display another one.
  if (value && !times.includes(value)) times.push(value);
  return (
    <select {...props} value={value}>
      <option value="">--:--</option>
      {times.sort().map((time) => <option key={time} value={time}>{time}</option>)}
    </select>
  );
}
