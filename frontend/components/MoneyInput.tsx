"use client";

import { type ChangeEvent } from "react";

const formatter = new Intl.NumberFormat("vi-VN");

/**
 * A money amount input. The caller still receives and stores a plain digit
 * string (e.g. "120000") for the API; the field only displays it grouped
 * with thousand separators (e.g. "120.000") while the person types.
 */
export function MoneyInput({
  value,
  onChange,
  placeholder,
  className,
  id,
  name,
  required,
  disabled,
  ariaLabel,
}: {
  value: string;
  onChange: (digitsOnly: string) => void;
  placeholder?: string;
  className?: string;
  id?: string;
  name?: string;
  required?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  const digits = value.replace(/\D/g, "");
  const displayValue = digits ? formatter.format(Number(digits)) : "";

  const handleChange = (event: ChangeEvent<HTMLInputElement>) => {
    onChange(event.target.value.replace(/\D/g, ""));
  };

  return (
    <input
      type="text"
      inputMode="numeric"
      autoComplete="off"
      id={id}
      name={name}
      required={required}
      disabled={disabled}
      value={displayValue}
      onChange={handleChange}
      placeholder={placeholder}
      aria-label={ariaLabel}
      className={className}
    />
  );
}
