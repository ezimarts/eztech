(() => {
  const config = window.EZI_PORTAL;
  const portal = document.querySelector('#client-portal');
  const support = document.querySelector('#supportForm');
  const status = document.querySelector('#portalStatus');
  const login = document.querySelector('#portalLogin');
  const reset = document.querySelector('#portalReset');
  const account = document.querySelector('#portalAccount');
  const applications = document.querySelector('#portalApplications');
  const more = document.querySelector('#portalMore');
  const callback = location.origin + '/';
  const sessionKey = 'ezi-portal-session';
  const flowKey = 'ezi-portal-login';
  let cursor;
  let sessionTimer;
  const navSignIn = document.querySelector('#navSignIn');
  const navSignOut = document.querySelector('#navSignOut');
  const navEmail = document.querySelector('#navEmail');

  function updateAccountControls() {
    clearTimeout(sessionTimer);
    const current = session();
    navSignIn.hidden = Boolean(current);
    navSignOut.hidden = !current;
    let email = '';
    if (current) {
      try {
        const payload = current.token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
        const bytes = Uint8Array.from(atob(payload), character => character.charCodeAt(0));
        email = JSON.parse(new TextDecoder().decode(bytes)).email || '';
      } catch {
        email = '';
      }
      sessionTimer = setTimeout(() => {
        updateAccountControls();
        showApplications();
      }, Math.max(0, current.expires - Date.now()));
    }
    navEmail.textContent = email;
    navEmail.hidden = !email;
  }


  function session() {
    const stored = JSON.parse(sessionStorage.getItem(sessionKey) || 'null');
    return stored && stored.expires > Date.now() ? stored : null;
  }

  function encode(bytes) {
    return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }

  async function request(path, { token, body } = {}) {
    const response = await fetch(config.api + path, {
      method: body ? 'POST' : 'GET',
      headers: {
        ...(token && { Authorization: token }),
        ...(body && { 'Content-Type': 'application/json' }),
      },
      body: body && JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      sessionStorage.removeItem(sessionKey);
    updateAccountControls();
      account.hidden = true;
      login.hidden = false;
      throw new Error('Your session expired. Please sign in again.');
    }
    if (!response.ok) throw new Error(data.message || 'Please try again.');
    return data;
  }

  function applicationPayment(item) {
    const invoice = item.invoice;
    const panel = document.createElement('div');
    panel.className = 'application-payment';
    const title = document.createElement('strong');
    const dollars = new Intl.NumberFormat('en-US', { style:'currency', currency:'USD' }).format(Number(invoice.amountCents) / 100);
    title.textContent = ['Invoice ' + invoice.id, dollars, invoice.status].join(' · ');
    panel.append(title);
    if (invoice.status === 'Paid') return panel;

    const feedback = document.createElement('p');
    feedback.setAttribute('role', 'status');
    const addAction = (label, action) => {
      const control = document.createElement('button');
      control.type = 'button';
      control.className = 'btn btn-ghost';
      control.textContent = label;
      control.addEventListener('click', async () => {
        const current = session();
        if (!current) return showApplications();
        control.disabled = true;
        feedback.textContent = '';
        try {
          const result = await request('/applications', {
            token: current.token,
            body: {action, applicationId:item.applicationId}
          });
          if (result.checkoutUrl) {
            const target = new URL(result.checkoutUrl);
            if (target.origin !== 'https://checkout.stripe.com') throw new Error('Unexpected checkout address.');
            location.assign(target.href);
            return;
          }
          if (action === 'chooseZelle' || result.status === 'Paid') await showApplications();
          else feedback.textContent = 'Payment status: ' + result.status;
        } catch (error) {
          feedback.textContent = error.message;
        } finally {
          control.disabled = false;
        }
      });
      panel.append(control);
    };

    if (invoice.status === 'Awaiting Zelle') {
      const instructions = document.createElement('p');
      instructions.textContent = 'In your bank’s app, send ' + dollars + ' to ' + invoice.zelleRecipient + '. Use ' + invoice.id + ' as the memo. We’ll mark it paid after verifying the deposit.';
      panel.append(instructions);
    } else {
      if (invoice.stripeAvailable) addAction('Pay with Stripe', 'stripeCheckout');
      if (invoice.zelleAvailable && !invoice.stripeStarted) addAction('Choose Zelle', 'chooseZelle');
    }
    addAction('Check payment status', 'invoiceStatus');
    panel.append(feedback);
    return panel;
  }

  async function showApplications(append = false) {
    const current = session();
    if (!current) {
      account.hidden = true;
      login.hidden = false;
      status.textContent = 'Sign in to view your applications.';
      return;
    }

    account.hidden = false;
    login.hidden = true;
    status.textContent = 'Loading applications…';
    more.disabled = true;
    try {
      const returnUrl = new URL(location.href);
      const paidProject = returnUrl.searchParams.get('paid_project');
      if (!append && paidProject) {
        await request('/applications', {token: current.token, body: {action:'invoiceStatus', applicationId:paidProject}});
        returnUrl.searchParams.delete('paid_project');
        history.replaceState(null, '', returnUrl);
      }
      const result = await request('/applications' + (append ? '?before=' + encodeURIComponent(cursor) : ''), {
        token: current.token,
      });
      if (!append) applications.replaceChildren();
      for (const item of result.applications) {
        const row = document.createElement('li');
        const service = document.createElement('strong');
        service.textContent = item.service;
        const details = document.createElement('small');
        details.textContent = [item.status, new Date(item.createdAt).toLocaleDateString(), item.applicationId].join(' · ');
        row.append(service, details);
        if (item.invoice) {
          row.append(applicationPayment(item));
        } else {
          const paymentStatus = document.createElement('small');
          paymentStatus.textContent = 'No invoice has been issued for this project yet.';
          row.append(paymentStatus);
        }
        applications.append(row);
      }
      cursor = result.next;
      more.hidden = !cursor;
      status.textContent = applications.children.length ? '' : 'You have no applications yet.';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      more.disabled = false;
    }
  }

  if (!config) {
    status.textContent = 'The client portal is temporarily unavailable.';
    portal.querySelector('#portalLogin').disabled = true;
    navSignIn.disabled = true;
    support.querySelector('button').disabled = true;
    support.querySelector('[role="status"]').textContent = 'The support form is temporarily unavailable.';
    return;
  }

  async function startSignIn(path, button, failureMessage) {
    button.disabled = true;
    try {
      const verifier = encode(crypto.getRandomValues(new Uint8Array(32)));
      const state = encode(crypto.getRandomValues(new Uint8Array(32)));
      const challenge = encode(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier))));
      sessionStorage.setItem(flowKey, JSON.stringify({ verifier, state }));
      location.assign(config.cognito + path + '?' + new URLSearchParams({
        response_type: 'code', client_id: config.client, redirect_uri: callback,
        scope: 'openid email', state, code_challenge: challenge, code_challenge_method: 'S256',
      }));
    } catch {
      status.textContent = failureMessage;
      button.disabled = false;
    }
  }

  login.addEventListener('click', () => startSignIn(
    '/oauth2/authorize', login, 'Unable to open sign-in. Please try again.',
  ));
  if (reset) {
    reset.hidden = false;
    reset.addEventListener('click', () => startSignIn(
      '/forgotPassword', reset, 'Unable to open password reset. Please try again.',
    ));
  }

  navSignIn.addEventListener('click', () => startSignIn(
    '/oauth2/authorize', navSignIn, 'Unable to open sign-in. Please try again.',
  ));
  navSignOut.addEventListener('click', () => document.querySelector('#portalLogout').click());

  document.querySelector('#portalLogout').addEventListener('click', () => {
    sessionStorage.removeItem(sessionKey);
    updateAccountControls();
    location.assign(config.cognito + '/logout?' + new URLSearchParams({ client_id: config.client, logout_uri: callback }));
  });
  document.querySelector('#portalRefresh').addEventListener('click', () => showApplications());
  more.addEventListener('click', () => showApplications(true));

  async function finishSignIn() {
    const params = new URLSearchParams(location.search);
    if (params.has('code') || params.has('error')) {
      const flow = JSON.parse(sessionStorage.getItem(flowKey) || 'null');
      sessionStorage.removeItem(flowKey);
      history.replaceState(null, '', '/#client-portal');
      portal.scrollIntoView();
      if (!flow || flow.state !== params.get('state') || !params.has('code')) {
        throw new Error('Sign-in could not be completed. Please try again.');
      }
      const response = await fetch(config.cognito + '/oauth2/token', {
        method: 'POST',
        body: new URLSearchParams({
          grant_type: 'authorization_code', client_id: config.client, redirect_uri: callback,
          code: params.get('code'), code_verifier: flow.verifier,
        }),
      });
      if (!response.ok) throw new Error('Sign-in could not be completed. Please try again.');
      const tokens = await response.json();
      sessionStorage.setItem(sessionKey, JSON.stringify({
        token: tokens.id_token,
        expires: Date.now() + tokens.expires_in * 1000 - 5000,
      }));
    }
    updateAccountControls();
    if (session()) await showApplications();
  }

  const applicationForm = document.querySelector('#applicationForm');
  let pendingApplication;
  applicationForm.addEventListener('input', () => { pendingApplication = undefined; });
  applicationForm.addEventListener('submit', async event => {
    event.preventDefault();
    const feedback = applicationForm.querySelector('[role="status"]');
    const button = applicationForm.querySelector('button');
    const current = session();
    if (!current) {
      feedback.textContent = 'Your session expired. Sign in again to submit.';
      login.hidden = false;
      return;
    }

    pendingApplication ||= new Date().toISOString().replace(/\D/g, '') + '000-' + crypto.randomUUID().replace(/-/g, '');
    button.disabled = true;
    try {
      const body = Object.fromEntries(new FormData(applicationForm));
      body.applicationId = pendingApplication;
      const result = await request('/applications', { token: current.token, body });
      applicationForm.reset();
      pendingApplication = undefined;
      feedback.textContent = 'Application received. Reference ' + result.applicationId;
      await showApplications();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  support.addEventListener('submit', async event => {
    event.preventDefault();
    const button = support.querySelector('button');
    const feedback = support.querySelector('[role="status"]');
    button.disabled = true;
    feedback.textContent = 'Sending your message…';
    try {
      const result = await request('/support', { body: Object.fromEntries(new FormData(support)) });
      feedback.textContent = result.message;
      support.reset();
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  finishSignIn().catch(error => { status.textContent = error.message; });
})();
