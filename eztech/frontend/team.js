(() => {
  const $ = id => document.getElementById(id);
  const config = window.EZI_TEAM;
  const callback = location.origin + '/team.html';
  const tokenKey = 'ezi-workforce-token';
  const flowKey = 'ezi-workforce-flow';
  const projectStatuses = ['Submitted', 'In review', 'In progress', 'Completed', 'Need info', 'Closed'];
  const taskStatuses = ['Assigned', 'In progress', 'Blocked', 'Completed', 'Cancelled'];
  let data;
  let saveEdit;
  const isAdmin = () => data.role === 'admin';
  const message = text => { $('notice').textContent = text; };

  function node(tag, text = '') {
    const result = document.createElement(tag);
    result.textContent = text;
    return result;
  }

  function options(select, values, placeholder) {
    select.replaceChildren();
    if (placeholder) select.add(new Option(placeholder, ''));
    values.forEach(([value, text]) => select.add(new Option(text, value)));
  }

  function row(table, cells) {
    const tr = node('tr');
    cells.forEach(content => {
      const td = node('td');
      if (content instanceof Node) td.append(content);
      else td.textContent = content ?? '';
      tr.append(td);
    });
    table.append(tr);
  }

  function empty(table, count, text) {
    if (table.children.length) return;
    row(table, [text]);
    table.firstChild.firstChild.colSpan = count;
  }

  function button(text, action) {
    const result = node('button', text);
    result.type = 'button';
    result.className = 'secondary';
    result.addEventListener('click', action);
    return result;
  }

  function encode(bytes) {
    return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  async function login(path) {
    const verifier = encode(crypto.getRandomValues(new Uint8Array(32)));
    const state = encode(crypto.getRandomValues(new Uint8Array(32)));
    const challenge = encode(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))));
    sessionStorage.setItem(flowKey, JSON.stringify({ verifier, state }));
    const params = new URLSearchParams({
      client_id: config.clientId, redirect_uri: callback, response_type: 'code',
      scope: 'openid email', state, code_challenge_method: 'S256', code_challenge: challenge
    });
    location.assign(config.auth + path + '?' + params);
  }

  async function finishLogin() {
    const query = new URLSearchParams(location.search);
    if (!query.has('code') && !query.has('error')) return;
    const flow = JSON.parse(sessionStorage.getItem(flowKey) || 'null');
    sessionStorage.removeItem(flowKey);
    history.replaceState(null, '', callback);
    if (!flow || query.get('state') !== flow.state || !query.has('code')) throw new Error('Sign-in could not be completed. Please try again.');
    const result = await fetch(config.auth + '/oauth2/token', {
      method: 'POST',
      body: new URLSearchParams({
        grant_type: 'authorization_code', client_id: config.clientId, redirect_uri: callback,
        code: query.get('code'), code_verifier: flow.verifier
      })
    });
    if (!result.ok) throw new Error('Sign-in could not be completed. Please try again.');
    const tokens = await result.json();
    sessionStorage.setItem(tokenKey, tokens.id_token);
  }

  async function api(payload) {
    const headers = { Authorization: sessionStorage.getItem(tokenKey) || '' };
    const init = { headers };
    if (payload) {
      init.method = 'POST';
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(payload);
    }
    const result = await fetch(config.api, init);
    if (result.status === 401) {
      sessionStorage.removeItem(tokenKey);
      $('dashboard').hidden = true;
      $('signin').hidden = false;
      throw new Error('Your session expired. Sign in again.');
    }
    const body = await result.json();
    if (!result.ok) throw new Error(body.message || 'The request could not be completed.');
    return body;
  }

  const active = task => !['Completed', 'Cancelled'].includes(task.status);
  const overdue = task => active(task) && Date.parse(task.due) < Date.now();
  const date = value => new Date(value).toLocaleDateString();
  const time = value => new Date(value).toLocaleString();
  const staffName = id => data.staff.find(person => person.id === id)?.name || (isAdmin() ? 'Former staff' : 'You');
  const projectLabel = project => [project.service, project.name].filter(Boolean).join(' · ');
  const matches = (filter, ...values) => values.filter(Boolean).join(' ').toLowerCase().includes(filter.trim().toLowerCase());

  const projectKey = item => JSON.stringify([item.owner, item.applicationId]);
  const intakeStatuses = ['Submitted', 'Assigned', 'In review', 'In progress', 'Completed', 'Blocked', 'Need info', 'Closed'];
  let projectSummaries;

  function projectSummary(project, tasks) {
    const current = tasks.filter(task => task.status !== 'Cancelled');
    const open = current.filter(active);
    const assigned = open.length ? open : current;
    const assignees = [...new Set(assigned.map(task => staffName(task.assignee)))].join(', ');
    let status = project.status;
    if (!['Closed', 'Need info'].includes(status) && current.length) {
      if (!open.length) status = 'Completed';
      else if (open.some(task => task.status === 'Blocked')) status = 'Blocked';
      else if (current.some(task => task.status === 'In progress' || task.status === 'Completed' || Number(task.progress) > 0)) status = 'In progress';
      else status = 'Assigned';
    }
    return { status, assignees: assignees || 'Unassigned' };
  }

  function renderProjects() {
    const target = $('projects');
    target.replaceChildren();
    const status = $('project-filter').value;
    const submitted = $('project-date').value;
    [...data.projects].sort((a,b) => Date.parse(b.createdAt) - Date.parse(a.createdAt)).forEach(project => {
      const summary = projectSummaries.get(projectKey(project));
      if (!matches($('project-search').value, project.name, project.service, project.applicationId, project.email, isAdmin() ? summary.assignees : null)
          || (status && summary.status !== status)
          || (submitted && date(project.createdAt) !== date(submitted + 'T00:00:00'))) return;
      const details = node('div', projectLabel(project));
      details.append(node('div', project.applicationId));
      const cells = [details, date(project.createdAt)];
      if (isAdmin()) cells.push(summary.assignees);
      cells.push(summary.status, button('View project', () => editProject(project, summary.status)));
      row(target, cells);
    });
    empty(target, isAdmin() ? 5 : 4, 'No matching projects.');
  }

  function renderTasks() {
    const target = $('tasks');
    target.replaceChildren();
    const status = $('task-filter').value;
    [...data.tasks].sort((a,b) => Date.parse(a.due) - Date.parse(b.due)).forEach(task => {
      const name = staffName(task.assignee);
      if (!matches($('task-search').value, task.title, task.applicationId, name) || (status && task.status !== status)) return;
      const schedule = node('div', 'Starts ' + time(task.start));
      const due = node('div', 'Due ' + time(task.due));
      if (overdue(task)) { due.className = 'overdue'; due.append(' · Overdue'); }
      schedule.append(due);
      const title = node('div', task.title);
      title.append(node('div', task.applicationId));
      row(target, [title, name, schedule, task.status, task.progress + '%', button('View task', () => editTask(task))]);
    });
    empty(target, 6, 'No matching tasks.');
  }

  function statusCounts(statuses, items) {
    const counts = new Map(statuses.map(status => [status, 0]));
    for (const item of items) counts.set(item.status, (counts.get(item.status) || 0) + 1);
    return counts;
  }

  function renderMetrics(id, entries) {
    const target = $(id);
    target.replaceChildren();
    for (const [label, count] of entries) {
      const card = node('div');
      card.className = 'metric';
      card.append(node('strong', count), label);
      target.append(card);
    }
  }

  function render() {
    const byProject = new Map();
    if (isAdmin()) {
      for (const task of data.tasks) {
        const key = projectKey(task);
        if (!byProject.has(key)) byProject.set(key, []);
        byProject.get(key).push(task);
      }
    }
    projectSummaries = new Map(data.projects.map(project => {
      const key = projectKey(project);
      return [key, projectSummary(project, byProject.get(key) || [])];
    }));
    $('signin').hidden = true;
    $('dashboard').hidden = false;
    $('admin-tools').hidden = !isAdmin();
    $('project-assignee').hidden = !isAdmin();
    const filter = $('project-filter');
    const previousStatus = filter.value;
    options(filter, (isAdmin() ? intakeStatuses : projectStatuses).map(value => [value,value]), 'All statuses');
    if ([...filter.options].some(option => option.value === previousStatus)) filter.value = previousStatus;
    $('title').textContent = isAdmin() ? 'Admin dashboard' : 'Staff dashboard';
    $('project-heading').textContent = isAdmin() ? 'Project intake' : 'My active projects';
    $('task-heading').textContent = isAdmin() ? 'Task schedule' : 'My assigned tasks';
    renderMetrics('metrics', [['Projects', data.projects.length], ['Open tasks', data.tasks.filter(active).length], ['Overdue', data.tasks.filter(overdue).length]]);
    $('status-metrics').hidden = !isAdmin();
    if (isAdmin()) {
      renderMetrics('project-metrics', statusCounts(intakeStatuses, projectSummaries.values()));
      renderMetrics('task-metrics', statusCounts(taskStatuses, data.tasks));
    }
    if (isAdmin()) {
      const staff = $('staff');
      staff.replaceChildren();
      data.staff.forEach(person => {
        const tasks = data.tasks.filter(task => task.assignee === person.id);
        row(staff, [person.name, tasks.filter(active).length, tasks.filter(task => task.status === 'In progress').length, tasks.filter(overdue).length]);
      });
      empty(staff, 4, 'No active staff accounts.');
      const { project, assignee } = $('assign').elements;
      const previousProject = project.value;
      const previousAssignee = assignee.value;
      options(project, data.projects.map(item => [projectKey(item), projectLabel(item)]), 'Select a project');
      options(assignee, data.staff.map(person => [person.id, person.name]), 'Select a staff member');
      if ([...project.options].some(option => option.value === previousProject)) project.value = previousProject;
      if ([...assignee.options].some(option => option.value === previousAssignee)) assignee.value = previousAssignee;
    }
    renderProjects();
    renderTasks();
  }

  async function refresh() {
    const control = $('refresh');
    if (control.disabled) return;
    control.disabled = true;
    try { data = await api(); render(); }
    finally { control.disabled = false; }
  }

  function field(label, control) {
    const wrapper = node('label', label);
    wrapper.append(control);
    return wrapper;
  }

  function edit(title, fields, save) {
    $('edit-title').textContent = title;
    $('edit-fields').replaceChildren(...fields);
    $('edit-notice').textContent = '';
    $('save').hidden = !save;
    saveEdit = save;
    $('editor').showModal();
  }

  function invoiceControls(project) {
    const section = node('section');
    section.append(node('h3', 'Project invoice'));
    const invoice = project.invoice;
    if (invoice) {
      const amount = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'}).format(Number(invoice.amountCents) / 100);
      section.append(node('p', [invoice.id, amount, invoice.status, invoice.paidVia].filter(Boolean).join(' · ')));
      if (invoice.status !== 'Awaiting Zelle') return section;
    }

    const input = node('input');
    const notice = node('p');
    notice.setAttribute('role', 'status');
    input.maxLength = invoice ? 100 : 9;
    if (!invoice) input.inputMode = 'decimal';
    const control = button(invoice ? 'Record verified Zelle payment' : 'Create invoice', async () => {
      if (!input.value.trim()) {
        notice.textContent = invoice ? 'Enter the bank payment reference.' : 'Enter an invoice amount.';
        return;
      }
      control.disabled = true;
      try {
        await api({
          action: invoice ? 'confirmZelle' : 'createInvoice',
          owner: project.owner,
          applicationId: project.applicationId,
          ...(invoice ? {reference:input.value} : {amount:input.value})
        });
        $('editor').close();
        message(invoice ? 'Zelle payment recorded.' : 'Invoice created.');
        await refresh();
      } catch (error) {
        if ($('editor').open) notice.textContent = error.message;
        else message(error.message);
      } finally { control.disabled = false; }
    });
    if (invoice) section.append(node('p','Verify the deposit in your bank account before recording payment.'));
    section.append(field(invoice ? 'Bank payment reference' : 'Amount in USD', input), control, notice);
    return section;
  }

  function editProject(project, displayedStatus) {
    const fields = [node('p', project.applicationId), node('p', 'Status: ' + displayedStatus)];
    const description = node('p', project.message);
    description.className = 'project-message';
    fields.push(description);
    let save;
    if (isAdmin()) {
      const details = node('p', [project.name, project.email, project.phone].filter(Boolean).join(' · '));
      const select = node('select');
      options(select, projectStatuses.map(status => [status,status]));
      select.value = project.status;
      fields.push(details, field('Project status', select));
      if (project.owner === 'guest') {
        const invoiceInfo = node('section');
        invoiceInfo.append(
          node('h3', 'Project invoice'),
          node('p', 'This inquiry was submitted as a guest. To invoice through the portal, ask the client to sign in and submit the project through their client account.')
        );
        fields.push(invoiceInfo);
      } else {
        fields.push(invoiceControls(project));
      }
      save = () => api({action:'projectStatus', owner:project.owner, applicationId:project.applicationId, status:select.value});
    }
    edit(projectLabel(project), fields, save);
  }

  function editTask(task) {
    const status = node('select');
    const statuses = isAdmin() ? taskStatuses : taskStatuses.filter(value => value !== 'Cancelled');
    options(status, statuses.map(value => [value,value]));
    status.value = task.status;
    const progress = node('input');
    Object.assign(progress, {type:'number', min:'0', max:'100', step:'1', value:task.progress, required:true});
    const note = node('textarea', task.note);
    note.maxLength = 2000;
    note.rows = 4;
    if (!isAdmin() && task.status === 'Cancelled') {
      edit(task.title, [node('p','Cancelled'), node('p',task.note)]);
      return;
    }
    edit(task.title, [field('Status',status), field('Progress (%)',progress), field('Work note or blocker',note)], () =>
      api({action:'updateTask', taskId:task.taskId, version:Number(task.version), status:status.value, progress:progress.valueAsNumber, note:note.value})
    );
  }

  options($('project-filter'), projectStatuses.map(value => [value,value]), 'All statuses');
  options($('task-filter'), taskStatuses.map(value => [value,value]), 'All statuses');
  ['project-search','project-filter','project-date'].forEach(id => $(id).addEventListener('input', renderProjects));
  ['task-search','task-filter'].forEach(id => $(id).addEventListener('input', renderTasks));
  $('close').addEventListener('click', () => $('editor').close());
  $('edit').addEventListener('submit', async event => {
    event.preventDefault();
    if (!saveEdit) return;
    $('save').disabled = true;
    try {
      await saveEdit();
      $('editor').close();
      message('Changes saved.');
      await refresh();
    } catch (error) {
      if ($('editor').open) $('edit-notice').textContent = error.message;
      else message(error.message);
    } finally { $('save').disabled = false; }
  });
  $('assign').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('button[type="submit"]');
    const values = Object.fromEntries(new FormData(form));
    const project = data.projects.find(item => projectKey(item) === values.project);
    if (!project || !values.assignee) return;
    submit.disabled = true;
    try {
      await api({
        action:'createTask', owner:project.owner, applicationId:project.applicationId,
        assignee:values.assignee, title:values.title, start:new Date(values.start).toISOString(), due:new Date(values.due).toISOString()
      });
      form.reset();
      message('Task assigned.');
      await refresh();
    } catch (error) { message(error.message); }
    finally { submit.disabled = false; }
  });
  $('invite').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    $('invite-notice').textContent = '';
    try {
      const result = await api({action:'inviteStaff', ...Object.fromEntries(new FormData(form))});
      $('invite-notice').textContent = result.message;
      form.reset();
      await refresh();
    } catch (error) { $('invite-notice').textContent = error.message; }
    finally { submit.disabled = false; }
  });
  $('refresh').addEventListener('click', () => refresh().catch(error => message(error.message)));
  if (!config) {
    $('login').disabled = true;
    $('reset').disabled = true;
    message('Workforce sign-in is available after the dashboard infrastructure is configured.');
    return;
  }
  $('login').addEventListener('click', () => login('/login').catch(error => message(error.message)));
  $('reset').addEventListener('click', () => login('/forgotPassword').catch(error => message(error.message)));
  $('logout').addEventListener('click', () => {
    sessionStorage.removeItem(tokenKey);
    location.assign(config.auth + '/logout?' + new URLSearchParams({client_id: config.clientId, logout_uri: callback}));
  });
  window.setInterval(() => {
    if (data?.role === 'admin' && !$('dashboard').hidden && !document.hidden && !$('editor').open) {
      refresh().catch(error => message(error.message));
    }
  }, 15000);
  finishLogin().then(() => sessionStorage.getItem(tokenKey) ? refresh() : null).catch(error => message(error.message));
})();
