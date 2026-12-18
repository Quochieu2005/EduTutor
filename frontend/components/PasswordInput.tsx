"use client";

import { EyeInvisibleOutlined, EyeOutlined } from "@ant-design/icons";
import { useState, type InputHTMLAttributes } from "react";

/** A password field with a show/hide button. */
export function PasswordInput({ className = "", ...props }: InputHTMLAttributes<HTMLInputElement>) {
  const [visible, setVisible] = useState(false);
  return (
    <span className="relative block">
      <input {...props} type={visible ? "text" : "password"} className={`${className} pr-12`} />
      <button
        type="button"
        onClick={() => setVisible((current) => !current)}
        aria-label={visible ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
        className="absolute bottom-0 right-0 grid h-11 w-11 place-items-center text-slate-400 hover:text-slate-700"
      >
        {visible ? <EyeInvisibleOutlined /> : <EyeOutlined />}
      </button>
    </span>
  );
}
