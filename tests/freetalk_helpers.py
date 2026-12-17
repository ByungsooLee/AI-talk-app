"""フリートーク単体テスト用ヘルパ（モックのみ）。"""


def give_name(sess, utterance: str, ack: str = "はい"):
    """名乗りを送り、名前が取れたらそのまま確定（確認往復なし）。ack は互換のため残す。"""
    _ = ack
    return sess.next_chunk(listener=utterance)
