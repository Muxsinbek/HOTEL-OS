# Узбекский: строки на вычитку носителем

`messages/uz.json` сейчас содержит английский текст-заглушку — машинного перевода в нём нет
намеренно. Ниже — все строки интерфейса гостя: en и ru как контекст, столбец «uz» пустой.
Заполненные строки переносятся в `messages/uz.json`, после чего из него убирается ключ
`__review`, а из этого файла — соответствующая строка.

Что уже на узбекском и вычитки не требует: названия и описания услуг, подписи полей форм
и варианты ответов — они приходят из каталога услуг (`backend/app/modules/catalog/`).

| key | en | ru | uz |
|---|---|---|---|
| `app.title` | Guest services | Сервисы для гостя | |
| `nav.services` | Services | Услуги | |
| `nav.requests` | My requests | Мои заявки | |
| `room.label` | Room {number} | Номер {number} | |
| `language.label` | Language | Язык | |
| `menu.heading` | How can we help? | Чем помочь? | |
| `menu.empty.title` | No services yet | Услуг пока нет | |
| `menu.empty.body` | Reception can take your request by phone or at the desk. | Ресепшен примет заявку по телефону или на стойке. | |
| `form.required` | Required | Обязательно | |
| `form.optional` | optional | необязательно | |
| `form.comment` | Comment | Комментарий | |
| `form.comment.placeholder` | Anything we should know? | Что нам стоит знать? | |
| `form.submit` | Send request | Отправить заявку | |
| `form.sending` | Sending… | Отправляем… | |
| `form.back` | Back | Назад | |
| `form.error.required` | Please fill this in | Заполните, пожалуйста | |
| `form.error.tooShort` | Please add a little more | Добавьте чуть подробнее | |
| `form.error.chooseOne` | Choose at least one | Выберите хотя бы один вариант | |
| `time.now` | Now | Сейчас | |
| `time.in30` | In 30 min | Через 30 мин | |
| `time.in60` | In an hour | Через час | |
| `time.other` | Pick a time | Выбрать время | |
| `time.chosen` | At {time} | В {time} | |
| `toggle.yes` | Yes | Да | |
| `toggle.no` | No | Нет | |
| `requests.heading` | My requests | Мои заявки | |
| `requests.empty.title` | Nothing ordered yet | Вы ещё ничего не заказывали | |
| `requests.empty.body` | Order a taxi, ask for towels or tell us about a problem in the room. | Вызовите такси, попросите полотенца или расскажите о проблеме в номере. | |
| `requests.empty.action` | Choose a service | Выбрать услугу | |
| `requests.number` | Request #{number} | Заявка №{number} | |
| `requests.open` | Open | Открыть | |
| `status.new` | Sent | Отправлена | |
| `status.accepted` | Accepted | Принята | |
| `status.in_progress` | In progress | В работе | |
| `status.done` | Done | Выполнена | |
| `status.cancelled` | Cancelled | Отменена | |
| `status.new.hint` | Reception sees your request | Ресепшен видит вашу заявку | |
| `status.accepted.hint` | Reception is on it | Ресепшен взял заявку | |
| `status.in_progress.hint` | On the way | Уже в пути | |
| `status.done.hint` | Completed | Готово | |
| `status.cancelled.hint` | Cancelled | Отменена | |
| `detail.cancel` | Cancel request | Отменить заявку | |
| `detail.cancelling` | Cancelling… | Отменяем… | |
| `detail.cancelConfirm` | Cancel this request? | Отменить эту заявку? | |
| `detail.cancelKeep` | Keep it | Оставить | |
| `detail.history` | History | История | |
| `detail.feedback.question` | Was everything alright? | Всё прошло хорошо? | |
| `detail.feedback.up` | Yes, thanks | Да, спасибо | |
| `detail.feedback.down` | Not really | Не очень | |
| `detail.feedback.thanks` | Thank you — reception will see this. | Спасибо — ресепшен это увидит. | |
| `detail.live` | Updating live | Обновляется автоматически | |
| `detail.offline` | Reconnecting… | Восстанавливаем связь… | |
| `error.title` | Something went wrong | Что-то пошло не так | |
| `error.reception.title` | Please ask at reception | Обратитесь на ресепшен | |
| `error.reception.body` | This QR code is no longer active. Reception will give you a new one or take your request directly. | Этот QR-код больше не действует. На ресепшене дадут новый или примут заявку сами. | |
| `error.session.title` | Your session has ended | Сессия закончилась | |
| `error.session.body` | Scan the QR code in your room again, or ask at reception. | Отсканируйте QR-код в номере ещё раз или обратитесь на ресепшен. | |
| `error.link.title` | This link is incomplete | Ссылка неполная | |
| `error.link.body` | Scan the QR code in your room again. If it still fails, ask at reception. | Отсканируйте QR-код в номере ещё раз. Если не получится — обратитесь на ресепшен. | |
| `error.service.title` | This service is unavailable | Услуга недоступна | |
| `error.service.body` | The hotel has just turned it off. Reception can still help you. | Отель только что её отключил. Ресепшен всё равно поможет. | |
| `error.rate.title` | That's a lot of requests | Слишком много заявок подряд | |
| `error.rate.body` | Please wait {minutes} min and try again, or call reception. | Подождите {minutes} мин и попробуйте снова или позвоните на ресепшен. | |
| `error.network.title` | No connection | Нет связи | |
| `error.network.body` | We kept your request. Tap retry when the network is back — it will not be sent twice. | Заявку мы сохранили. Нажмите «Повторить», когда появится сеть, — дважды она не уйдёт. | |
| `error.retry` | Try again | Повторить | |
| `error.toServices` | To services | К услугам | |
| `error.notFound.title` | Request not found | Заявка не найдена | |
| `error.notFound.body` | It may belong to another stay. Open your list of requests. | Возможно, она относится к другому заезду. Откройте список своих заявок. | |
| `error.cancelLate.title` | Too late to cancel | Отменить уже поздно | |
| `error.cancelLate.body` | Reception has already started working on it. Call reception if plans changed. | Ресепшен уже занимается заявкой. Если планы изменились, позвоните на ресепшен. | |
