"""フリートーク単体テスト用ヘルパ（モックのみ）。"""


def give_name(sess, utterance: str, ack: str = "はい"):
    """名乗り → candidate 確認 → ack で確定。確定後のパックを返す。"""
    pack = sess.next_chunk(listener=utterance)
    if getattr(sess, "name_state", None) == "candidate":
        pack = sess.next_chunk(listener=ack)
    return pack
