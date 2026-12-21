from __future__ import annotations

from typing import Any

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

try:
    from langchain_groq import ChatGroq
except ImportError:
    ChatGroq = None

from .config import AppConfig


class NarrativeLLM:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.client: Any | None = None
        if config.groq_api_key and ChatGroq is not None:
            self.client = ChatGroq(
                api_key=config.groq_api_key,
                model=config.groq_model,
                temperature=0.2,
            )

    def render_executive_summary(
        self,
        headline_metrics: list[dict[str, str]],
        key_points: list[str],
        alerts: list[str],
        refinement: bool = False,
    ) -> str:
        if not self.client:
            return self._fallback_summary(headline_metrics, key_points, alerts, refinement)

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are an executive business intelligence analyst. Write concise, high-signal summaries for business leaders.",
                ),
                (
                    "human",
                    "Write a short executive summary using these headline metrics: {headline_metrics}. "
                    "Explain these analytical findings: {key_points}. Mention these alerts when relevant: {alerts}. "
                    "{refinement_instruction}",
                ),
            ]
        )
        chain = prompt | self.client | StrOutputParser()

        try:
            return chain.invoke(
                {
                    "headline_metrics": headline_metrics,
                    "key_points": key_points,
                    "alerts": alerts,
                    "refinement_instruction": (
                        "Be more explicit about uncertainty and next data questions."
                        if refinement
                        else "Keep the tone confident and decision-oriented."
                    ),
                }
            ).strip()
        except Exception:
            return self._fallback_summary(headline_metrics, key_points, alerts, refinement)

    def render_strategy_narrative(
        self,
        executive_summary: str,
        actions: list[str],
        confidence: float,
    ) -> str:
        if not self.client:
            return self._fallback_strategy(executive_summary, actions, confidence)

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You turn analytical findings into crisp business recommendations with explicit prioritization.",
                ),
                (
                    "human",
                    "Based on this executive summary: {executive_summary}. "
                    "Convert these proposed actions into a concise strategy narrative: {actions}. "
                    "Current evidence confidence is {confidence}.",
                ),
            ]
        )
        chain = prompt | self.client | StrOutputParser()

        try:
            return chain.invoke(
                {
                    "executive_summary": executive_summary,
                    "actions": actions,
                    "confidence": f"{confidence:.2f}",
                }
            ).strip()
        except Exception:
            return self._fallback_strategy(executive_summary, actions, confidence)

    def answer_business_question(
        self,
        question: str,
        context: dict[str, Any],
    ) -> str:
        if not self.client:
            return self._fallback_question_answer(question, context)

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a business intelligence assistant. Answer the user's question using only the supplied analysis context. If the answer is uncertain, say so directly and keep the answer concise.",
                ),
                (
                    "human",
                    "Question: {question}. Analysis context: {context}.",
                ),
            ]
        )
        chain = prompt | self.client | StrOutputParser()

        try:
            return chain.invoke({"question": question, "context": context}).strip()
        except Exception:
            return self._fallback_question_answer(question, context)

    @staticmethod
    def _fallback_summary(
        headline_metrics: list[dict[str, str]],
        key_points: list[str],
        alerts: list[str],
        refinement: bool,
    ) -> str:
        metrics_text = ", ".join(f"{item['label']}: {item['value']}" for item in headline_metrics[:4])
        findings_text = " ".join(key_points[:3])
        alert_text = alerts[0] if alerts else "No critical alerts were raised."
        refinement_text = (
            " The evidence base is thin, so recommendations should be validated with domain owners."
            if refinement
            else ""
        )
        return (
            f"The analysis covers {metrics_text}. {findings_text} {alert_text}"
            f"{refinement_text}"
        ).strip()

    @staticmethod
    def _fallback_strategy(executive_summary: str, actions: list[str], confidence: float) -> str:
        action_text = " ".join(actions[:3]) if actions else "Maintain monitoring while gathering more evidence."
        confidence_text = "high" if confidence >= 0.75 else "moderate" if confidence >= 0.55 else "limited"
        return (
            f"{executive_summary} Recommended next moves focus on execution discipline: {action_text} "
            f"Evidence confidence is {confidence_text}, so action owners should verify assumptions before scaling changes."
        ).strip()

    @staticmethod
    def _fallback_question_answer(question: str, context: dict[str, Any]) -> str:
        summary = str(context.get("executive_summary") or "No executive summary is available.")
        headline_metrics = context.get("headline_metrics", [])
        metrics_text = ", ".join(
            f"{item.get('label', 'Metric')}: {item.get('value', 'n/a')}"
            for item in headline_metrics[:3]
            if isinstance(item, dict)
        )
        if metrics_text:
            return f"{summary} Relevant metrics for '{question}' include {metrics_text}."
        return summary