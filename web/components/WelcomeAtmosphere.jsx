"use client";
import { useEffect, useRef } from "react";

export default function WelcomeAtmosphere() {
  const lightRef = useRef(null);
  useEffect(() => {
    const light = lightRef.current;
    const surface = light.parentElement;
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    const pointer = matchMedia('(hover: hover) and (pointer: fine)');
    let frame = null;
    let current = null;
    let target = null;
    const stop = () => {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
      light.removeAttribute('data-active');
      current = null;
    };
    const paint = () => {
      current.x += (target.x - current.x) * .16;
      current.y += (target.y - current.y) * .16;
      light.style.transform = `translate3d(${current.x}px, ${current.y}px, 0)`;
      if (Math.hypot(target.x - current.x, target.y - current.y) > .2) {
        frame = requestAnimationFrame(paint);
      } else frame = null;
    };
    const move = event => {
      if (motion.matches || !pointer.matches || event.pointerType !== 'mouse') return;
      const bounds = surface.getBoundingClientRect();
      target = { x: event.clientX - bounds.left - 260, y: event.clientY - bounds.top - 260 };
      if (!current) current = { ...target };
      light.setAttribute('data-active', 'true');
      if (frame === null) frame = requestAnimationFrame(paint);
    };
    const visibility = () => { if (document.hidden) stop(); };
    surface.addEventListener('pointermove', move, { passive: true });
    surface.addEventListener('pointerleave', stop);
    window.addEventListener('blur', stop);
    document.addEventListener('visibilitychange', visibility);
    motion.addEventListener('change', stop);
    pointer.addEventListener('change', stop);
    return () => {
      stop();
      surface.removeEventListener('pointermove', move);
      surface.removeEventListener('pointerleave', stop);
      window.removeEventListener('blur', stop);
      document.removeEventListener('visibilitychange', visibility);
      motion.removeEventListener('change', stop);
      pointer.removeEventListener('change', stop);
    };
  }, []);
  return <div ref={lightRef} className="home-pointer-light" aria-hidden="true" />;
}
