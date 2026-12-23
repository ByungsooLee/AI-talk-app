"""Consent page copy — DRAFT pending legal review and owner approval.

DO NOT treat this text as final. NSW filming/consent wording remains PENDING.
"""

from __future__ import annotations

DRAFT_BANNER = (
    "⚠ DRAFT — NOT LEGAL ADVICE. Pending legal review and owner approval. "
    "Do not use for real participants until approved."
)

CONSENT_DRAFT_EN = f"""
# TeaTender Conversation Consent (DRAFT)

{DRAFT_BANNER}

## What this is
TeaTender records conversations so one AI can form a personality over time
(a documentary of that process). Spec: Product Requirements v2.0 (2026-12-22).

## What we collect (draft)
- Audio of the conversation (and optional camera frames for scene understanding)
- A transcript derived from audio
- Your optional first name or nickname for on-site coordination only

## What we do NOT do in Phase 1–4
- Face recognition / biometric storage
- Selling your personal data

## Your rights (draft)
- You may withdraw consent. We will stop new processing, remove public content
  we control, and delete or quarantine private media per our deletion workflow.
- Third-party copies (screenshots, reuploads) may be outside our control — this
  limit will be stated clearly in the final approved text.

## Filming location (draft)
- Location-specific NSW permissions are NOT finalized. Owner and legal review pending.

---
Version label: consent-draft-v0
"""

CONSENT_DRAFT_JA = f"""
# TeaTender 会話同意書（ドラフト）

{DRAFT_BANNER}

## これは何か
TeaTender は、ひとつの AI が対話を通じて人格を形成していく過程を記録します
（仕様：Product Requirements v2.0 / 2026-12-22）。

## 取得する情報（案）
- 会話の音声（任意で周囲理解のためのカメラフレーム）
- 音声から作る文字起こし
- 現場調整用の任意の呼び名

## Phase 1〜4 で行わないこと
- 顔認証・生体情報の保存
- 個人データの売却

## あなたの権利（案）
- 同意を撤回できます。新規処理を止め、当社が管理する公開物を削除し、
  非公開メディアは削除ワークフローに従って削除または隔離します。
- 第三者による転載などは完全に消せない場合がある旨を、最終版で明示します。

## 撮影場所（案）
- NSW 州の場所ごとの許可要否は未確定です。オーナー確認・法務レビュー待ち。

---
版ラベル: consent-draft-v0
"""


def draft_bodies() -> dict[str, str]:
    return {"en": CONSENT_DRAFT_EN.strip(), "ja": CONSENT_DRAFT_JA.strip()}
