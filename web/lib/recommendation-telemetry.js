"use client";
import { useEffect } from "react";
import { trackAiEvent } from "./ai-operations";

export function useRecommendationImpressions(ref, active, conversationId, publicationId) {
  useEffect(() => {
    if (!active || !conversationId || !publicationId || !ref.current || !window.IntersectionObserver) return;
    const timers = new Map();
    const seen = new Set();
    const observer = new IntersectionObserver(entries => {
      entries.forEach(entry => {
        const node = entry.target;
        if (entry.isIntersecting && entry.intersectionRatio >= 0.5 && !document.hidden && !seen.has(node) && !timers.has(node)) {
          timers.set(node, setTimeout(() => {
            timers.delete(node);
            if (document.hidden) return;
            seen.add(node);
            trackAiEvent("recommendation_impression", { conversation_id: conversationId, publication_id: publicationId, unit_id: node.dataset.aiUnit });
          }, 1000));
        } else if (timers.has(node)) { clearTimeout(timers.get(node)); timers.delete(node); }
      });
    }, { threshold: [0, 0.5] });
    ref.current.querySelectorAll("[data-ai-unit]").forEach(node => observer.observe(node));
    const hide = () => { if (document.hidden) { timers.forEach(clearTimeout); timers.clear(); } };
    document.addEventListener("visibilitychange", hide);
    return () => { observer.disconnect(); timers.forEach(clearTimeout); document.removeEventListener("visibilitychange", hide); };
  }, [ref, active, conversationId, publicationId]);
}
