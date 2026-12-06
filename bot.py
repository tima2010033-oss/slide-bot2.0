# --- ОСТАВИТЬ ОТЗЫВ ---
@dp.callback_query(F.data == "leave_feedback")
async def feedback_start(call: CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    _, banned, last_feedback = get_user(uid)
    if banned:
        await call.answer("Вы забанены.", show_alert=True)
        return

    now = int(time.time())
    if now - last_feedback < COOLDOWN:
        left = COOLDOWN - (now - last_feedback)
        mins = left // 60 + 1
        await call.answer(f"Ты уже оставлял отзыв недавно. Попробуй через ~{mins} мин.", show_alert=True)
        return

    await state.set_state(FeedbackForm.waiting_feedback)
    # ИСПОЛЬЗУЕМ answer ВМЕСТО edit_text, ЧТОБЫ ПРИСЛАТЬ НОВОЕ СООБЩЕНИЕ
    await call.message.answer(
        "✍️ <b>Напиши свой отзыв о презентации</b>\n\n"
        "Можешь написать, что понравилось, что можно улучшить, или просто слова благодарности. "
        "Я прочитаю и обязательно учту!"
    )
    await call.answer()