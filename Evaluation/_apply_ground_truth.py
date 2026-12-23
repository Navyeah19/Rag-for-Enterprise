"""Legacy guard: the canonical PDF contains questions, not an answer key.

Do not use hand-authored historical ground truth with the new question set.
"""
raise SystemExit(
    "Ground-truth injection is disabled: Querya_New_Dataset_300_Test_Questions.pdf "
    "is the question source and contains no verified answer key."
)
