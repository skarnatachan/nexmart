// Toggles between the "Get Help" card and the chat widget, and manages the (client-side only) transcript.
(function () {
    var getHelpSection = document.getElementById('get-help-section');
    var chatSection = document.getElementById('help-chat-section');
    var getHelpBtn = document.getElementById('get-help-btn');
    var closeBtn = document.getElementById('close-chat-btn');
    var form = document.getElementById('chat-form');
    var input = document.getElementById('chat-input');
    var messages = document.getElementById('chat-messages');
    if (!getHelpSection || !chatSection || !getHelpBtn || !form || !input || !messages) return;

    var ERROR_REPLY = "Sorry, something went wrong sending your message. Please try again.";
    var chatUrl = form.dataset.chatUrl;
    var csrfToken = form.querySelector('input[name=csrfmiddlewaretoken]').value;
    var submitBtn = form.querySelector('button[type=submit]');

    function openChat() {
        getHelpSection.classList.add('hidden');
        chatSection.classList.remove('hidden');
        loadHistory();
        input.focus();
    }
    function closeChat() {
        chatSection.classList.add('hidden');
        getHelpSection.classList.remove('hidden');
    }
    function appendMessage(text, from) {
        var row = document.createElement('div');
        var bubble = document.createElement('div');
        bubble.className = 'max-w-[80%] rounded-base px-3 py-2 text-sm';
        bubble.textContent = text;
        if (from === 'user') {
            row.className = 'flex justify-end';
            bubble.className += ' bg-brand text-white';
        } else {
            row.className = 'flex items-start gap-2';
            var avatar = document.createElement('span');
            avatar.className = 'flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-tertiary-medium text-xs font-semibold text-body';
            avatar.textContent = 'NM';
            bubble.className += ' bg-neutral-secondary-medium text-heading';
            row.appendChild(avatar);
        }
        row.appendChild(bubble);
        messages.appendChild(row);
        messages.scrollTop = messages.scrollHeight;
    }
    function showTyping() {
        var row = document.createElement('div');
        row.className = 'flex items-start gap-2';
        var avatar = document.createElement('span');
        avatar.className = 'flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-tertiary-medium text-xs font-semibold text-body';
        avatar.textContent = 'NM';
        var bubble = document.createElement('div');
        bubble.className = 'max-w-[80%] rounded-base bg-neutral-secondary-medium px-3 py-2 text-sm italic text-body-subtle';
        bubble.textContent = 'Typing...';
        row.appendChild(avatar);
        row.appendChild(bubble);
        messages.appendChild(row);
        messages.scrollTop = messages.scrollHeight;
        return row;
    }
    // Load this user's earlier messages for this order the first time the chat is opened.
    var historyLoaded = false;
    async function loadHistory() {
        if (historyLoaded) return;
        historyLoaded = true;  // set up front so a double click can't append the history twice
        try {
            var response = await fetch(chatUrl, {
                headers: {"Accept": "application/json"},
                credentials: 'same-origin',
            });
            if (!response.ok) throw new Error('HTTP ' + response.status);
            var data = await response.json();
            data.messages.forEach(function (m) {
                appendMessage(m.content, m.role === 'user' ? 'user' : 'support');
            });
        } catch (error) {
            historyLoaded = false;  // allow a retry the next time the chat is opened
            console.error('Could not load chat history:', error);
        }
    }
    async function sendMessage(text) {
        var typingRow = showTyping();
        var replyText = ERROR_REPLY;
        var body2 = JSON.stringify({messages: text})
        console.log("messages : ", messages);
        console.log("chatUrl : ", chatUrl);
        console.log("input : ", input);
        console.log("body2 : ", body2)
        try {
            var response = await fetch(chatUrl, {
                method: 'POST',
                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": csrfToken,
                },
                body: JSON.stringify({messages: text}),
            });
            var data = await response.json();
            if (response.ok) {
                replyText = data.reply;
            } else {
                if (response.status === 429 || response.status === 400) replyText = data.error || replyText;
                console.error('Chat request failed:', response.status, data);
            }
        } catch (error) {
            // fall through with ERROR_REPLY (the customer sees the generic message)
            console.error('Chat request failed:', error);
        }
        typingRow.remove();
        appendMessage(replyText, 'support');
    }

    getHelpBtn.addEventListener('click', openChat);
    if (closeBtn) closeBtn.addEventListener('click', closeChat);
    form.addEventListener('submit', function (e) {
        e.preventDefault();
        var text = input.value.trim();
        if (!text) return;
        appendMessage(text, 'user');
        input.value = '';
        submitBtn.disabled = true;
        sendMessage(text).finally(function () {
            submitBtn.disabled = false;
        });
    });
})();
