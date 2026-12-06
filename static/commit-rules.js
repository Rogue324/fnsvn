// Commit policy controls are attached when a repository detail is displayed.
new MutationObserver(() => {
  const actions = document.querySelector('.detail-actions');
  if (!actions || actions.querySelector('[data-commit-rules]') || !state.detail) return;
  const button = document.createElement('button');
  button.className = 'button small';
  button.textContent = '提交规则与通知';
  button.dataset.commitRules = '';
  button.addEventListener('click', async () => {
    if (state.repositoryBusy || state.settingsSaving) return;
    try {
      const repo = state.detail.name;
      const config = await api(`${repoApi(repo)}/commit-rules`);
      const blockedText = Array.isArray(config.blockedExtensions) ? config.blockedExtensions.join(', ') : '';
      openModal('提交规则与通知', `<p class="field-help">不符合提交规则时将在提交前拒绝。通知以 JSON POST 发送，失败不会撤销已完成的提交。已有 hooks 会继续执行。</p><label>提交说明最少字符数（0 为不限制）<input name="minMessageLength" type="number" min="0" max="10000" step="1" value="${esc(config.minMessageLength ?? 0)}" required></label><label>提交说明正则表达式（可留空）<input name="messageRegex" type="text" maxlength="500" value="${esc(config.messageRegex || '')}" placeholder="例如 ^(feat|fix|docs):|#\\d+"></label><p class="field-help">使用正则搜索匹配提交说明，例如要求包含任务号或固定前缀。</p><label>单文件大小上限（MB，0 为不限制）<input name="maxFileSizeMB" type="number" min="0" max="10240" step="1" value="${esc(config.maxFileSizeMB ?? 0)}" required></label><label>禁止提交的后缀或目录名（逗号或空格分隔，可留空）<input name="blockedExtensions" type="text" maxlength="1000" value="${esc(blockedText)}" placeholder="例如 .tmp, .log, .mp4, node_modules"></label><p class="field-help">以 . 开头匹配文件后缀（如 .tmp、.mp4）；其他匹配完整目录名或文件名（如 node_modules、Thumbs.db），不区分大小写。</p><label>通知地址（可留空）<input name="notificationUrl" type="url" maxlength="2048" value="${esc(config.notificationUrl || '')}" placeholder="https://example.com/webhook"></label><div class="notify-test-row"><button type="button" class="button small" id="test-notify-btn">测试通知</button><span class="field-help" id="test-notify-status" role="status"></span></div>`, async values => {
        const blocked = (values.blockedExtensions || '').split(/[\s,;，；]+/).map(s => s.trim()).filter(Boolean);
        await api(`${repoApi(repo)}/commit-rules`, {
          method: 'PUT',
          body: {
            minMessageLength: Number(values.minMessageLength),
            messageRegex: (values.messageRegex || '').trim(),
            maxFileSizeMB: Number(values.maxFileSizeMB),
            blockedExtensions: blocked,
            notificationUrl: (values.notificationUrl || '').trim(),
          },
        });
        toast('提交规则已保存');
      });
      const testBtn = document.getElementById('test-notify-btn');
      const testStatus = document.getElementById('test-notify-status');
      if (testBtn) {
        testBtn.addEventListener('click', async () => {
          const urlInput = document.querySelector('#modal-form input[name="notificationUrl"]');
          const url = urlInput ? urlInput.value.trim() : '';
          if (!url) { testStatus.textContent = '请先填写通知地址'; return; }
          testBtn.disabled = true;
          testStatus.textContent = '正在发送测试通知…';
          try {
            const res = await api(`${repoApi(repo)}/commit-rules/test-notify`, { method: 'POST', body: { notificationUrl: url } });
            testStatus.textContent = `发送成功（HTTP ${res.status}）`;
          } catch (error) {
            testStatus.textContent = error.message;
          } finally {
            testBtn.disabled = false;
          }
        });
      }
      const submit = document.querySelector('#modal-form [data-modal-submit]');
      if (submit) submit.textContent = '保存规则';
    } catch (error) { toast(error.message, true); }
  });
  actions.appendChild(button);
}).observe(document.getElementById('view-content'), {childList: true, subtree: true});
