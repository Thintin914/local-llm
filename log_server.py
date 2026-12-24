#!/usr/bin/env python3
"""Conversation log and knowledge-base website for the glasses agent."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import sqlite3
import string
import subprocess
import threading
import time
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml


ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.yaml"
RUNTIME_KEYS = (
    "host",
    "port",
    "db_path",
    "smtp_secret_path",
    "api_secret_path",
    "gateway_secret_path",
    "smtp_import_path",
    "username",
    "session_ttl_sec",
    "reset_ttl_sec",
    "reset_code_length",
    "reset_max_attempts",
    "login_limit",
    "login_window_sec",
    "forgot_limit",
    "forgot_window_sec",
    "reset_limit",
    "reset_window_sec",
    "max_body_bytes",
    "max_text",
    "context_hours",
    "context_recent",
)
RESTART_KEYS = ("host", "port", "db_path")
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="autocomplete" content="off">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'">
  <title>Glasses memory</title>
  <style>
    :root { color-scheme: light dark; }
    body { font-family: sans-serif; margin: 0; background: #111; color: #eee; line-height: 1.45; }
    header, main { max-width: 980px; margin: 0 auto; padding: 16px; }
    h1, h2 { margin: 0 0 12px; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; align-items: center; }
    .field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 16px; }
    .field label { font-weight: 600; }
    .field input[type=number], .field input[type=checkbox] { width: auto; }
    .field input:not([type=checkbox]) { width: 100%; }
    input, textarea, button, select { font: inherit; padding: 8px; }
    input, textarea { width: 100%; box-sizing: border-box; background: #1c1c1c; color: #eee; border: 1px solid #444; }
    input.secret { -webkit-text-security: disc; text-security: disc; }
    select, input[type=number] { width: auto; background: #1c1c1c; color: #eee; border: 1px solid #444; }
    button { cursor: pointer; }
    button:disabled { opacity: .45; cursor: default; }
    .tabs button.active, .pager button.current { outline: 2px solid #8ab4ff; }
    .card { border: 1px solid #333; padding: 14px; margin-bottom: 12px; background: #181818; }
    .meta { color: #aaa; font-size: 13px; margin-bottom: 8px; }
    .muted { color: #aaa; }
    .label { color: #8ab4ff; font-size: 12px; letter-spacing: .04em; text-transform: uppercase; margin: 8px 0 4px; }
    .text { white-space: pre-wrap; margin: 0; }
    .expandable { cursor: pointer; }
    .text.clip { max-height: 4.4em; overflow: hidden; }
    .expandable.expanded .text.clip { max-height: none; overflow: visible; }
    .expand-hint { color: #8ab4ff; font-size: 12px; margin-top: 6px; }
    .title { font-weight: 600; margin-bottom: 6px; }
    .pager { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin: 12px 0 20px; }
    .linkish { background: none; border: 0; color: #8ab4ff; padding: 0; }
    #status { min-height: 1.2em; }
  </style>
</head>
<body>
  <header>
    <div id="status" class="muted"></div>
  </header>
  <main>
    <section id="setupView" hidden>
      <h2>Create account</h2>
      <div class="card">
        <p class="muted">Set the website username and password. Secrets are entered later in Settings.</p>
        <div class="field"><label for="setupUsername">Username</label><input id="setupUsername" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
        <div class="field"><label for="setupPassword">Password</label><input id="setupPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
        <button id="setupBtn" type="button">Create account</button>
      </div>
    </section>
    <section id="loginView">
      <h2>Login</h2>
      <div class="card">
        <div class="row"><input id="loginUsername" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Username"></div>
        <div class="row"><input id="loginPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Password"></div>
        <div class="row">
          <button id="loginBtn" type="button">Login</button>
          <button id="forgotLink" class="linkish" type="button">Forgot password</button>
        </div>
      </div>
    </section>
    <section id="forgotView" hidden>
      <h2>Reset password</h2>
      <div class="card">
        <p class="muted">A reset code will be sent only to the recovery email saved in Settings.</p>
        <div class="row"><button id="sendCodeBtn" type="button">Send code</button></div>
        <div class="row"><input id="resetCode" autocomplete="off" maxlength="12" placeholder="Reset code"></div>
        <div class="row"><input id="resetPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="New password"></div>
        <div class="row">
          <button id="resetBtn" type="button">Reset password</button>
          <button id="backLoginBtn" class="linkish" type="button">Back to login</button>
        </div>
      </div>
    </section>
    <section id="appView" hidden>
      <div class="row">
        <button id="logoutBtn" type="button">Logout</button>
      </div>
      <div class="row tabs">
        <button data-tab="conversations" class="active" type="button">Conversations</button>
        <button data-tab="knowledge" type="button">Knowledge base</button>
        <button data-tab="settings" type="button">Settings</button>
      </div>
      <div class="row">
        <input id="query" autocomplete="off" placeholder="Search conversations and knowledge">
        <button id="searchBtn" type="button">Search</button>
        <button id="clearBtn" type="button">Clear</button>
      </div>
      <section id="conversationsTab">
        <h2>Conversations</h2>
        <p id="conversationSummary" class="muted"></p>
        <div class="pager" id="conversationPagerTop"></div>
        <div id="conversationList"></div>
        <div class="pager" id="conversationPagerBottom"></div>
      </section>
      <section id="knowledgeTab" hidden>
        <h2>Add knowledge</h2>
        <div class="card">
          <div class="row"><input id="topic" autocomplete="off" placeholder="Topic, for example DGX Spark"></div>
          <div class="row"><input id="title" autocomplete="off" placeholder="Title"></div>
          <div class="row"><textarea id="content" rows="5" placeholder="Facts the AI should remember about this topic"></textarea></div>
          <div class="row"><input id="tags" autocomplete="off" placeholder="Tags, comma separated"></div>
          <button id="addKnowledge" type="button">Save knowledge</button>
        </div>
        <h2>Saved knowledge</h2>
        <p id="knowledgeSummary" class="muted"></p>
        <div class="pager" id="knowledgePagerTop"></div>
        <div id="knowledgeList"></div>
        <div class="pager" id="knowledgePagerBottom"></div>
      </section>
      <section id="settingsTab" hidden>
        <h2>Log retention</h2>
        <div class="card">
          <p class="muted">Conversation logs older than the retention period, or beyond the size limit, are deleted automatically. Knowledge notes are kept.</p>
          <div class="field">
            <label for="retentionDays">Retention period (days)</label>
            <input id="retentionDays" type="number" min="0" step="1" value="0">
          </div>
          <p class="muted">Use 0 to keep logs with no time limit.</p>
          <div class="field">
            <label for="maxSizeMb">Size limit (MB)</label>
            <input id="maxSizeMb" type="number" min="0" step="0.1" value="0">
          </div>
          <p class="muted">Use 0 to keep logs with no size limit. When the stored logs exceed this size, the oldest conversations are deleted.</p>
          <p id="usageText" class="muted"></p>
          <button id="saveSettings" type="button">Save settings</button>
        </div>
        <h2>AI log reading</h2>
        <div class="card">
          <p class="muted">These settings control how the glasses AI reads conversation logs from this logging server.</p>
          <div class="field">
            <label for="contextHours">How recent (hours)</label>
            <input id="contextHours" type="number" min="0" step="1" value="0">
          </div>
          <p class="muted">The AI only reads logs from this many hours ago. Use 0 to read logs of any age.</p>
          <div class="field">
            <label for="contextRecent">How many logs</label>
            <input id="contextRecent" type="number" min="1" max="50" step="1" value="8">
          </div>
          <p class="muted">The AI reads at most this many of the newest matching logs.</p>
          <button id="saveMemoryBtn" type="button">Save AI log reading</button>
        </div>
        <h2>Account</h2>
        <div class="card">
          <p class="muted">Forgot password sends the reset code only to this recovery email.</p>
          <div class="field"><label for="accountEmail">Recovery email</label><input id="accountEmail" type="email" autocomplete="off"></div>
          <button id="saveEmail" type="button">Save recovery email</button>
        </div>
        <div class="card">
          <div class="field"><label for="currentPassword">Current password</label><input id="currentPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="newPassword">New password</label><input id="newPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <button id="changePassword" type="button">Reset password</button>
        </div>
        <h2>API keys</h2>
        <div class="card">
          <p class="muted">These keys stay on this server. Leave a field blank to keep the current value.</p>
          <div class="field"><label for="gatewayApiKey">Gateway API key</label><input id="gatewayApiKey" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="loggingApiSecret">Logging API secret</label><input id="loggingApiSecret" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <button id="saveSecretsBtn" type="button">Save API keys</button>
        </div>
        <h2>SMTP server</h2>
        <div class="card">
          <p class="muted">Used to send the reset code. Update this after login if the SMTP login or authorization code stops working.</p>
          <div class="field"><label for="smtpHost">SMTP host</label><input id="smtpHost" type="text" autocomplete="off"></div>
          <div class="field"><label for="smtpPort">SMTP port</label><input id="smtpPort" type="number" min="1" max="65535"></div>
          <div class="field"><label for="smtpUser">SMTP username</label><input id="smtpUser" type="text" autocomplete="off"></div>
          <div class="field"><label for="smtpPassword">SMTP password or authorization code</label><input id="smtpPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="smtpFrom">From email</label><input id="smtpFrom" type="email" autocomplete="off"></div>
          <div class="field"><label for="smtpSsl">Use SSL</label><input id="smtpSsl" type="checkbox"></div>
          <p class="muted">Leave the SMTP password blank to keep the current one.</p>
          <button id="saveSmtpBtn" type="button">Save SMTP</button>
        </div>
        <h2>Server paths and constants</h2>
        <div class="card">
          <p class="muted">Relative paths are resolved from the project folder, so this website can be copied to another server.</p>
          <div class="field"><label for="cfgHost">Listen host</label><input id="cfgHost" autocomplete="off"></div>
          <div class="field"><label for="cfgPort">Listen port</label><input id="cfgPort" type="number" min="1" max="65535"></div>
          <div class="field"><label for="cfgDbPath">Database file path</label><input id="cfgDbPath" autocomplete="off"></div>
          <div class="field"><label for="cfgSmtpSecretPath">SMTP secret file path</label><input id="cfgSmtpSecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgApiSecretPath">Logging API secret file path</label><input id="cfgApiSecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgGatewaySecretPath">Gateway API key file path</label><input id="cfgGatewaySecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgSmtpImportPath">Optional SMTP import JSON path</label><input id="cfgSmtpImportPath" autocomplete="off"></div>
          <div class="field"><label for="cfgUsername">Website username</label><input id="cfgUsername" autocomplete="off"></div>
          <div class="field"><label for="cfgSessionTtl">Session lifetime (seconds)</label><input id="cfgSessionTtl" type="number" min="60"></div>
          <div class="field"><label for="cfgResetTtl">Reset code lifetime (seconds)</label><input id="cfgResetTtl" type="number" min="60"></div>
          <div class="field"><label for="cfgResetCodeLength">Reset code length</label><input id="cfgResetCodeLength" type="number" min="4" max="12"></div>
          <div class="field"><label for="cfgResetMaxAttempts">Reset code max attempts</label><input id="cfgResetMaxAttempts" type="number" min="1"></div>
          <div class="field"><label for="cfgLoginLimit">Login attempt limit</label><input id="cfgLoginLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgLoginWindow">Login window (seconds)</label><input id="cfgLoginWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgForgotLimit">Forgot password limit</label><input id="cfgForgotLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgForgotWindow">Forgot password window (seconds)</label><input id="cfgForgotWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgResetLimit">Reset attempt limit</label><input id="cfgResetLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgResetWindow">Reset window (seconds)</label><input id="cfgResetWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgMaxBody">Max request bytes</label><input id="cfgMaxBody" type="number" min="1024"></div>
          <div class="field"><label for="cfgMaxText">Max text length</label><input id="cfgMaxText" type="number" min="100"></div>
          <p class="muted">Host, port, and database path changes need a website restart.</p>
          <button id="saveRuntimeBtn" type="button">Save paths and constants</button>
        </div>
      </section>
    </section>
  </main>
  <script>
    localStorage.removeItem("glassesMemoryToken");
    localStorage.removeItem("glassesMemoryPassword");
    sessionStorage.clear();
    let sessionToken = "";
    function maskSecrets() {
      const masked = CSS.supports("-webkit-text-security", "disc") || CSS.supports("text-security", "disc");
      document.querySelectorAll("input.secret").forEach(el => {
        el.setAttribute("autocomplete", "off");
        el.setAttribute("autocapitalize", "off");
        el.spellcheck = false;
        el.type = masked ? "text" : "password";
      });
    }
    const state = {
      conversations: { page: 1, pageSize: Number(localStorage.getItem("glassesMemoryConvPageSize") || 10) },
      knowledge: { page: 1, pageSize: Number(localStorage.getItem("glassesMemoryKnowPageSize") || 10) }
    };
    function headers() {
      return sessionToken ? { "Authorization": "Bearer " + sessionToken, "Content-Type": "application/json" } : { "Content-Type": "application/json" };
    }
    async function api(path, options) {
      const response = await fetch(path, Object.assign({ headers: headers() }, options || {}));
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || "Request failed");
      return data;
    }
    function setStatus(text) { document.getElementById("status").textContent = text || ""; }
    function showView(name) {
      document.getElementById("setupView").hidden = name !== "setup";
      document.getElementById("loginView").hidden = name !== "login";
      document.getElementById("forgotView").hidden = name !== "forgot";
      document.getElementById("appView").hidden = name !== "app";
    }
    async function loadSetupState() {
      try {
        const data = await api("/api/setup");
        showView(data.needs_setup ? "setup" : "login");
      } catch (err) {
        showView("login");
      }
    }
    function clearSecrets() {
      ["loginUsername", "loginPassword", "resetPassword", "currentPassword", "newPassword", "smtpPassword", "setupUsername", "setupPassword", "gatewayApiKey", "loggingApiSecret"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = "";
      });
    }
    async function loadSecrets() {
      const data = await api("/api/secrets");
      document.getElementById("gatewayApiKey").value = "";
      document.getElementById("loggingApiSecret").value = "";
      document.getElementById("gatewayApiKey").placeholder = data.gateway_api_key_set ? "Saved" : "";
      document.getElementById("loggingApiSecret").placeholder = data.logging_api_secret_set ? "Saved" : "";
    }
    async function loadSmtp() {
      const data = await api("/api/smtp");
      document.getElementById("smtpHost").value = data.host || "";
      document.getElementById("smtpPort").value = data.port || 465;
      document.getElementById("smtpUser").value = data.username || "";
      document.getElementById("smtpFrom").value = data.from_addr || "";
      document.getElementById("smtpSsl").checked = data.use_ssl !== false;
      document.getElementById("smtpPassword").value = "";
    }
    async function loadRuntime() {
      const data = await api("/api/runtime");
      document.getElementById("cfgHost").value = data.host || "";
      document.getElementById("cfgPort").value = data.port || "";
      document.getElementById("cfgDbPath").value = data.db_path || "";
      document.getElementById("cfgSmtpSecretPath").value = data.smtp_secret_path || "";
      document.getElementById("cfgApiSecretPath").value = data.api_secret_path || "";
      document.getElementById("cfgGatewaySecretPath").value = data.gateway_secret_path || "";
      document.getElementById("cfgSmtpImportPath").value = data.smtp_import_path || "";
      document.getElementById("cfgUsername").value = data.username || "";
      document.getElementById("cfgSessionTtl").value = data.session_ttl_sec || "";
      document.getElementById("cfgResetTtl").value = data.reset_ttl_sec || "";
      document.getElementById("cfgResetCodeLength").value = data.reset_code_length || "";
      document.getElementById("cfgResetMaxAttempts").value = data.reset_max_attempts || "";
      document.getElementById("cfgLoginLimit").value = data.login_limit || "";
      document.getElementById("cfgLoginWindow").value = data.login_window_sec || "";
      document.getElementById("cfgForgotLimit").value = data.forgot_limit || "";
      document.getElementById("cfgForgotWindow").value = data.forgot_window_sec || "";
      document.getElementById("cfgResetLimit").value = data.reset_limit || "";
      document.getElementById("cfgResetWindow").value = data.reset_window_sec || "";
      document.getElementById("cfgMaxBody").value = data.max_body_bytes || "";
      document.getElementById("cfgMaxText").value = data.max_text || "";
    }
    function block(label, text) {
      const wrap = document.createElement("div");
      const heading = document.createElement("div");
      heading.className = "label";
      heading.textContent = label;
      const body = document.createElement("p");
      body.className = "text";
      const full = text || "";
      body.textContent = full;
      wrap.appendChild(heading);
      wrap.appendChild(body);
      const longText = full.length > 280 || full.split("\n").length > 6;
      if (longText) {
        wrap.className = "expandable";
        body.classList.add("clip");
        const hint = document.createElement("div");
        hint.className = "expand-hint";
        hint.textContent = "Click to expand the full message";
        wrap.appendChild(hint);
        wrap.onclick = event => {
          event.stopPropagation();
          const expanded = wrap.classList.toggle("expanded");
          hint.textContent = expanded ? "Click to collapse" : "Click to expand the full message";
        };
      }
      return wrap;
    }
    function card(meta) {
      const el = document.createElement("div");
      el.className = "card";
      const metaEl = document.createElement("div");
      metaEl.className = "meta";
      metaEl.textContent = meta;
      el.appendChild(metaEl);
      return el;
    }
    function formatBytes(bytes) {
      if (bytes < 1024) return bytes + " B";
      if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
      return (bytes / (1024 * 1024)).toFixed(2) + " MB";
    }
    function renderPager(kind, data) {
      const current = state[kind];
      const totalPages = Math.max(1, data.total_pages || 1);
      current.page = Math.min(current.page, totalPages);
      ["Top", "Bottom"].forEach(suffix => {
        const prefix = kind === "conversations" ? "conversation" : kind;
        const pager = document.getElementById(prefix + "Pager" + suffix);
        pager.innerHTML = "";
        const sizeLabel = document.createElement("label");
        sizeLabel.textContent = "Logs per page";
        const sizeSelect = document.createElement("select");
        [5, 10, 20, 50, 100].forEach(value => {
          const option = document.createElement("option");
          option.value = String(value);
          option.textContent = String(value);
          if (value === current.pageSize) option.selected = true;
          sizeSelect.appendChild(option);
        });
        if (![5, 10, 20, 50, 100].includes(current.pageSize)) {
          const option = document.createElement("option");
          option.value = String(current.pageSize);
          option.textContent = String(current.pageSize);
          option.selected = true;
          sizeSelect.appendChild(option);
        }
        const custom = document.createElement("input");
        custom.type = "number";
        custom.min = "1";
        custom.max = "100";
        custom.placeholder = "Custom";
        custom.title = "Custom logs per page";
        sizeSelect.onchange = () => {
          current.pageSize = Number(sizeSelect.value);
          current.page = 1;
          localStorage.setItem(kind === "conversations" ? "glassesMemoryConvPageSize" : "glassesMemoryKnowPageSize", String(current.pageSize));
          loadAll();
        };
        custom.onchange = () => {
          const value = Math.min(100, Math.max(1, Number(custom.value) || current.pageSize));
          current.pageSize = value;
          current.page = 1;
          localStorage.setItem(kind === "conversations" ? "glassesMemoryConvPageSize" : "glassesMemoryKnowPageSize", String(current.pageSize));
          loadAll();
        };
        pager.appendChild(sizeLabel);
        pager.appendChild(sizeSelect);
        pager.appendChild(custom);
        const prev = document.createElement("button");
        prev.textContent = "Previous";
        prev.disabled = current.page <= 1;
        prev.onclick = () => { current.page -= 1; loadAll(); };
        pager.appendChild(prev);
        const start = Math.max(1, current.page - 2);
        const end = Math.min(totalPages, start + 4);
        for (let page = start; page <= end; page += 1) {
          const button = document.createElement("button");
          button.textContent = String(page);
          if (page === current.page) button.className = "current";
          button.onclick = () => { current.page = page; loadAll(); };
          pager.appendChild(button);
        }
        const next = document.createElement("button");
        next.textContent = "Next";
        next.disabled = current.page >= totalPages;
        next.onclick = () => { current.page += 1; loadAll(); };
        pager.appendChild(next);
        const info = document.createElement("span");
        info.className = "muted";
        info.textContent = "Page " + current.page + " of " + totalPages;
        pager.appendChild(info);
      });
    }
    function pageQuery(kind) {
      const current = state[kind];
      const query = document.getElementById("query").value.trim();
      const params = new URLSearchParams({
        page: String(current.page),
        page_size: String(current.pageSize)
      });
      if (query) params.set("q", query);
      return params.toString();
    }
    async function loadConversations() {
      const query = document.getElementById("query").value.trim();
      const data = await api("/api/conversations?" + pageQuery("conversations"));
      const list = document.getElementById("conversationList");
      list.innerHTML = "";
      const rows = data.conversations || [];
      const total = data.total || 0;
      const start = total ? ((data.page - 1) * data.page_size) + 1 : 0;
      const end = Math.min(total, data.page * data.page_size);
      document.getElementById("conversationSummary").textContent = total
        ? ("Showing " + start + "-" + end + " of " + total + " logs")
        : (query ? "No matching conversations." : "No conversations yet.");
      if (!rows.length) list.innerHTML = "<p class='muted'>" + (query ? "No matching conversations." : "No conversations yet.") + "</p>";
      rows.forEach(item => {
        const wrap = card((item.created_at || "") + " · " + (item.source || "glasses"));
        wrap.appendChild(block("User", item.user_text || ""));
        wrap.appendChild(block("AI", item.assistant_text || ""));
        if (item.tools) wrap.appendChild(block("Tools", item.tools));
        list.appendChild(wrap);
      });
      renderPager("conversations", data);
    }
    async function loadKnowledge() {
      const query = document.getElementById("query").value.trim();
      const data = await api("/api/knowledge?" + pageQuery("knowledge"));
      const list = document.getElementById("knowledgeList");
      list.innerHTML = "";
      const rows = data.knowledge || [];
      const total = data.total || 0;
      const start = total ? ((data.page - 1) * data.page_size) + 1 : 0;
      const end = Math.min(total, data.page * data.page_size);
      document.getElementById("knowledgeSummary").textContent = total
        ? ("Showing " + start + "-" + end + " of " + total + " notes")
        : (query ? "No matching knowledge." : "No knowledge entries yet.");
      if (!rows.length) list.innerHTML = "<p class='muted'>" + (query ? "No matching knowledge." : "No knowledge entries yet.") + "</p>";
      rows.forEach(item => {
        const wrap = card((item.topic || "general") + " · " + (item.updated_at || item.created_at || ""));
        const title = document.createElement("div");
        title.className = "title";
        title.textContent = item.title || "";
        wrap.appendChild(title);
        wrap.appendChild(block("Facts", item.content || ""));
        if (item.tags) wrap.appendChild(block("Tags", item.tags));
        const del = document.createElement("button");
        del.textContent = "Delete";
        del.onclick = async () => {
          await api("/api/knowledge/" + item.id, { method: "DELETE" });
          loadAll();
        };
        wrap.appendChild(del);
        list.appendChild(wrap);
      });
      renderPager("knowledge", data);
    }
    async function loadMemory() {
      const data = await api("/api/memory");
      document.getElementById("contextHours").value = data.context_hours;
      document.getElementById("contextRecent").value = data.context_recent;
    }
    async function loadSettings() {
      const data = await api("/api/settings");
      document.getElementById("retentionDays").value = data.retention_days;
      document.getElementById("maxSizeMb").value = data.max_size_mb;
      const usage = data.usage || {};
      document.getElementById("usageText").textContent =
        "Current logs: " + (usage.conversation_count || 0) +
        " conversations, " + formatBytes(usage.log_bytes || 0) +
        " of conversation text, database " + formatBytes(usage.db_bytes || 0) + ".";
      const account = await api("/api/account");
      document.getElementById("accountEmail").value = account.email || "";
    }
    async function loadAll() {
      try {
        setStatus("Loading...");
        await loadConversations();
        await loadKnowledge();
        await loadSettings();
        await loadMemory();
        await loadSmtp();
        await loadSecrets();
        await loadRuntime();
        setStatus("");
      } catch (err) {
        setStatus(err.message);
      }
    }
    document.getElementById("setupBtn").onclick = async () => {
      try {
        const data = await api("/api/setup", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("setupUsername").value.trim(),
            password: document.getElementById("setupPassword").value
          })
        });
        sessionToken = data.token || "";
        clearSecrets();
        showView("app");
        await loadAll();
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("loginBtn").onclick = async () => {
      try {
        const data = await api("/api/login", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("loginUsername").value.trim(),
            password: document.getElementById("loginPassword").value
          })
        });
        sessionToken = data.token || "";
        clearSecrets();
        showView("app");
        await loadAll();
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("forgotLink").onclick = () => { setStatus(""); showView("forgot"); };
    document.getElementById("saveMemoryBtn").onclick = async () => {
      try {
        await api("/api/memory", {
          method: "POST",
          body: JSON.stringify({
            context_hours: Number(document.getElementById("contextHours").value),
            context_recent: Number(document.getElementById("contextRecent").value)
          })
        });
        await loadMemory();
        setStatus("AI log reading settings saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveRuntimeBtn").onclick = async () => {
      try {
        const data = await api("/api/runtime", {
          method: "POST",
          body: JSON.stringify({
            host: document.getElementById("cfgHost").value.trim(),
            port: Number(document.getElementById("cfgPort").value),
            db_path: document.getElementById("cfgDbPath").value.trim(),
            smtp_secret_path: document.getElementById("cfgSmtpSecretPath").value.trim(),
            api_secret_path: document.getElementById("cfgApiSecretPath").value.trim(),
            gateway_secret_path: document.getElementById("cfgGatewaySecretPath").value.trim(),
            smtp_import_path: document.getElementById("cfgSmtpImportPath").value.trim(),
            username: document.getElementById("cfgUsername").value.trim(),
            session_ttl_sec: Number(document.getElementById("cfgSessionTtl").value),
            reset_ttl_sec: Number(document.getElementById("cfgResetTtl").value),
            reset_code_length: Number(document.getElementById("cfgResetCodeLength").value),
            reset_max_attempts: Number(document.getElementById("cfgResetMaxAttempts").value),
            login_limit: Number(document.getElementById("cfgLoginLimit").value),
            login_window_sec: Number(document.getElementById("cfgLoginWindow").value),
            forgot_limit: Number(document.getElementById("cfgForgotLimit").value),
            forgot_window_sec: Number(document.getElementById("cfgForgotWindow").value),
            reset_limit: Number(document.getElementById("cfgResetLimit").value),
            reset_window_sec: Number(document.getElementById("cfgResetWindow").value),
            max_body_bytes: Number(document.getElementById("cfgMaxBody").value),
            max_text: Number(document.getElementById("cfgMaxText").value)
          })
        });
        await loadRuntime();
        setStatus(data.restart_required ? "Paths and constants saved. Restart the website for host, port, or database path changes." : "Paths and constants saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSecretsBtn").onclick = async () => {
      try {
        await api("/api/secrets", {
          method: "POST",
          body: JSON.stringify({
            gateway_api_key: document.getElementById("gatewayApiKey").value,
            logging_api_secret: document.getElementById("loggingApiSecret").value
          })
        });
        await loadSecrets();
        setStatus("API keys saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSmtpBtn").onclick = async () => {
      try {
        await api("/api/smtp", {
          method: "POST",
          body: JSON.stringify({
            host: document.getElementById("smtpHost").value.trim(),
            port: Number(document.getElementById("smtpPort").value),
            smtp_username: document.getElementById("smtpUser").value.trim(),
            password: document.getElementById("smtpPassword").value,
            from_addr: document.getElementById("smtpFrom").value.trim(),
            use_ssl: document.getElementById("smtpSsl").checked
          })
        });
        document.getElementById("smtpPassword").value = "";
        setStatus("SMTP settings saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("backLoginBtn").onclick = () => { setStatus(""); showView("login"); };
    document.getElementById("sendCodeBtn").onclick = async () => {
      try {
        await api("/api/forgot", {
          method: "POST",
          body: JSON.stringify({})
        });
        setStatus("A 5 letter code was sent to the recovery email in Settings.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("resetBtn").onclick = async () => {
      try {
        await api("/api/reset", {
          method: "POST",
          body: JSON.stringify({
            code: document.getElementById("resetCode").value.trim(),
            password: document.getElementById("resetPassword").value
          })
        });
        clearSecrets();
        document.getElementById("resetCode").value = "";
        showView("login");
        setStatus("Password reset. Please login.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("logoutBtn").onclick = async () => {
      try { await api("/api/logout", { method: "POST", body: "{}" }); } catch (err) {}
      sessionToken = "";
      clearSecrets();
      showView("login");
      setStatus("");
    };
    document.querySelectorAll(".tabs button").forEach(button => {
      button.onclick = () => {
        document.querySelectorAll(".tabs button").forEach(item => item.classList.remove("active"));
        button.classList.add("active");
        const tab = button.dataset.tab;
        document.getElementById("conversationsTab").hidden = tab !== "conversations";
        document.getElementById("knowledgeTab").hidden = tab !== "knowledge";
        document.getElementById("settingsTab").hidden = tab !== "settings";
      };
    });
    document.getElementById("searchBtn").onclick = () => {
      state.conversations.page = 1;
      state.knowledge.page = 1;
      loadAll();
    };
    document.getElementById("clearBtn").onclick = () => {
      document.getElementById("query").value = "";
      state.conversations.page = 1;
      state.knowledge.page = 1;
      loadAll();
    };
    document.getElementById("query").addEventListener("keydown", event => {
      if (event.key === "Enter") {
        state.conversations.page = 1;
        state.knowledge.page = 1;
        loadAll();
      }
    });
    document.getElementById("addKnowledge").onclick = async () => {
      try {
        await api("/api/knowledge", {
          method: "POST",
          body: JSON.stringify({
            topic: document.getElementById("topic").value.trim(),
            title: document.getElementById("title").value.trim(),
            content: document.getElementById("content").value.trim(),
            tags: document.getElementById("tags").value.trim()
          })
        });
        document.getElementById("topic").value = "";
        document.getElementById("title").value = "";
        document.getElementById("content").value = "";
        document.getElementById("tags").value = "";
        state.knowledge.page = 1;
        await loadAll();
        setStatus("Knowledge saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSettings").onclick = async () => {
      try {
        const data = await api("/api/settings", {
          method: "POST",
          body: JSON.stringify({
            retention_days: Number(document.getElementById("retentionDays").value),
            max_size_mb: Number(document.getElementById("maxSizeMb").value)
          })
        });
        await loadAll();
        const deleted = data.deleted || {};
        setStatus("Settings saved. Deleted " + (deleted.total || 0) + " logs.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveEmail").onclick = async () => {
      try {
        await api("/api/account", {
          method: "POST",
          body: JSON.stringify({ email: document.getElementById("accountEmail").value.trim() })
        });
        setStatus("Recovery email saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("changePassword").onclick = async () => {
      try {
        await api("/api/password", {
          method: "POST",
          body: JSON.stringify({
            current_password: document.getElementById("currentPassword").value,
            new_password: document.getElementById("newPassword").value
          })
        });
        clearSecrets();
        setStatus("Password updated.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    maskSecrets();
    clearSecrets();
    loadSetupState();
  </script>
</body>
</html>
"""


def resolve_path(value, base):
    text = str(value or "").strip()
    if not text:
        return Path()
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path(base) / path
    return path.resolve()


def display_path(path, base):
    path = Path(path)
    try:
        return str(path.resolve().relative_to(Path(base).resolve()))
    except ValueError:
        return str(path)


def as_int(value, default, minimum=None, maximum=None):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = int(default)
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def load_settings(path):
    path = Path(path).expanduser().resolve()
    data = yaml.safe_load(path.read_text()) or {}
    server = data.get("server") or {}
    logging_server = data.get("logging_server") or {}
    base = path.parent
    settings = {
        "config_path": path,
        "base_dir": base,
        "host": str(logging_server.get("host") or "0.0.0.0"),
        "port": as_int(logging_server.get("port"), 8010, 1, 65535),
        "db_path": resolve_path(logging_server.get("db_path") or "data/glasses_memory.db", base),
        "smtp_secret_path": resolve_path(logging_server.get("smtp_secret_path") or "data/smtp.secret", base),
        "api_secret_path": resolve_path(logging_server.get("api_secret_path") or "data/log_api.secret", base),
        "gateway_secret_path": resolve_path(logging_server.get("gateway_secret_path") or server.get("gateway_secret_path") or "data/gateway.secret", base),
        "smtp_import_path": resolve_path(logging_server.get("smtp_import_path") or "", base) if str(logging_server.get("smtp_import_path") or "").strip() else Path(),
        "retention_days": float(logging_server.get("retention_days") or 0),
        "max_size_mb": float(logging_server.get("max_size_mb") or 0),
        "username": str(logging_server.get("username") or "admin"),
        "session_ttl_sec": as_int(logging_server.get("session_ttl_sec"), 43200, 60),
        "reset_ttl_sec": as_int(logging_server.get("reset_ttl_sec"), 900, 60),
        "reset_code_length": as_int(logging_server.get("reset_code_length"), 5, 4, 12),
        "reset_max_attempts": as_int(logging_server.get("reset_max_attempts"), 5, 1),
        "login_limit": as_int(logging_server.get("login_limit"), 8, 1),
        "login_window_sec": as_int(logging_server.get("login_window_sec"), 900, 1),
        "forgot_limit": as_int(logging_server.get("forgot_limit"), 3, 1),
        "forgot_window_sec": as_int(logging_server.get("forgot_window_sec"), 3600, 1),
        "reset_limit": as_int(logging_server.get("reset_limit"), 8, 1),
        "reset_window_sec": as_int(logging_server.get("reset_window_sec"), 900, 1),
        "max_body_bytes": as_int(logging_server.get("max_body_bytes"), 262144, 1024),
        "max_text": as_int(logging_server.get("max_text"), 20000, 100),
        "context_hours": as_int(logging_server.get("context_hours"), 0, 0, 8760),
        "context_recent": as_int(logging_server.get("context_recent"), 8, 1, 50),
        "context_chars": as_int(logging_server.get("context_chars"), 12000, 500, 20000),
        "smtp": logging_server.get("smtp") or {},
        "seed_username": str(logging_server.get("username") or "admin"),
    }
    settings["api_key"] = load_log_api_key(
        settings["api_secret_path"],
        str(logging_server.get("api_key") or server.get("api_key") or ""),
    )
    return settings


def parse_page(query):
    try:
        page = int((query.get("page") or ["1"])[0])
    except ValueError:
        page = 1
    try:
        page_size = int((query.get("page_size") or ["10"])[0])
    except ValueError:
        page_size = 10
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    return page, page_size, (query.get("q") or [""])[0]


class Store:
    def __init__(self, db_path, defaults=None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.defaults = defaults or {}
        self.runtime = self.defaults
        self._init()
        self.enforce_retention()

    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self):
        with self.lock, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL,
                    tools TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
                    user_text, assistant_text, tools, summary, content='conversations', content_rowid='id'
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                    topic, title, content, tags, content='knowledge', content_rowid='id'
                );
                """
            )
            existing = {
                row["key"]: row["value"]
                for row in conn.execute("SELECT key, value FROM settings").fetchall()
            }
            if "retention_days" not in existing:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    ("retention_days", str(self.defaults.get("retention_days", 0))),
                )
            if "max_size_mb" not in existing:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    ("max_size_mb", str(self.defaults.get("max_size_mb", 0))),
                )
            self.ensure_auth_tables(conn)

    def _setting(self, conn, key, default="0"):
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def get_settings(self):
        with self.lock, self.connect() as conn:
            retention_days = float(self._setting(conn, "retention_days", "0") or 0)
            max_size_mb = float(self._setting(conn, "max_size_mb", "0") or 0)
        return {
            "retention_days": retention_days,
            "max_size_mb": max_size_mb,
            "usage": self.usage(),
        }

    def save_settings(self, payload):
        try:
            retention_days = float(payload.get("retention_days"))
            max_size_mb = float(payload.get("max_size_mb"))
        except (TypeError, ValueError):
            raise ValueError("retention_days and max_size_mb must be numbers")
        if retention_days < 0 or max_size_mb < 0:
            raise ValueError("retention_days and max_size_mb cannot be negative")
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("retention_days", str(retention_days)),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("max_size_mb", str(max_size_mb)),
            )
        deleted = self.enforce_retention()
        result = self.get_settings()
        result["deleted"] = deleted
        return result

    def overlay_runtime(self, settings):
        with self.lock, self.connect() as conn:
            rows = {
                item["key"]: item["value"]
                for item in conn.execute("SELECT key, value FROM settings").fetchall()
            }
        base = settings.get("base_dir") or ROOT
        for key in RUNTIME_KEYS:
            stored = rows.get("runtime_" + key)
            if stored is None:
                continue
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                settings[key] = resolve_path(stored, base) if stored else Path()
            elif key in ("host", "username"):
                settings[key] = stored
            elif key == "port":
                settings[key] = as_int(stored, settings.get("port") or 8010, 1, 65535)
            elif key == "context_hours":
                settings[key] = as_int(stored, settings.get(key) or 0, 0, 8760)
            elif key == "context_recent":
                settings[key] = as_int(stored, settings.get(key) or 8, 1, 50)
            else:
                settings[key] = as_int(stored, settings.get(key) or 1, 1)
        if settings.get("api_secret_path"):
            settings["api_key"] = load_log_api_key(settings["api_secret_path"], settings.get("api_key") or "")
        self.runtime = settings
        return settings

    def public_runtime(self):
        base = self.runtime.get("base_dir") or ROOT
        data = {}
        for key in RUNTIME_KEYS:
            value = self.runtime.get(key)
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                data[key] = display_path(value, base) if value else ""
            else:
                data[key] = value
        return data

    def save_runtime(self, payload):
        base = self.runtime.get("base_dir") or ROOT
        updated = {}
        host = str(payload.get("host") or "").strip()
        if not host or any(ord(ch) < 32 for ch in host):
            raise ValueError("enter a listen host")
        updated["host"] = host
        updated["port"] = as_int(payload.get("port"), 0, 1, 65535)
        if updated["port"] < 1:
            raise ValueError("enter a valid listen port")
        for key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path"):
            value = str(payload.get(key) or "").strip()
            if not value or "\x00" in value:
                raise ValueError("enter a valid %s" % key.replace("_", " "))
            updated[key] = value
        updated["smtp_import_path"] = str(payload.get("smtp_import_path") or "").strip()
        username = str(payload.get("username") or "").strip()
        if not username or len(username) > 80 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid website username")
        updated["username"] = username
        limits = {
            "session_ttl_sec": (60, None),
            "reset_ttl_sec": (60, None),
            "reset_code_length": (4, 12),
            "reset_max_attempts": (1, None),
            "login_limit": (1, None),
            "login_window_sec": (1, None),
            "forgot_limit": (1, None),
            "forgot_window_sec": (1, None),
            "reset_limit": (1, None),
            "reset_window_sec": (1, None),
            "max_body_bytes": (1024, None),
            "max_text": (100, None),
        }
        for key, (minimum, maximum) in limits.items():
            updated[key] = as_int(payload.get(key), 0, minimum, maximum)
            if updated[key] < minimum:
                raise ValueError("enter a valid %s" % key.replace("_", " "))
        restart_required = any(
            str(updated[key]) != str(display_path(self.runtime.get(key), base) if key == "db_path" else self.runtime.get(key))
            for key in RESTART_KEYS
        )
        with self.lock, self.connect() as conn:
            for key, value in updated.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    ("runtime_" + key, str(value)),
                )
            conn.execute("UPDATE users SET username = ?", (username,))
        for key, value in updated.items():
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                self.runtime[key] = resolve_path(value, base) if value else Path()
            else:
                self.runtime[key] = value
        if self.runtime.get("api_secret_path"):
            self.runtime["api_key"] = load_log_api_key(self.runtime["api_secret_path"], self.runtime.get("api_key") or "")
        result = self.public_runtime()
        result["restart_required"] = restart_required
        return result

    def get_memory_settings(self):
        return {
            "context_hours": int(self.runtime.get("context_hours") or 0),
            "context_recent": int(self.runtime.get("context_recent") or 8),
        }

    def save_memory_settings(self, payload):
        hours = as_int(payload.get("context_hours"), -1, 0, 8760)
        recent = as_int(payload.get("context_recent"), 0, 1, 50)
        if hours < 0:
            raise ValueError("enter how recent the AI should read logs, in hours")
        if recent < 1:
            raise ValueError("enter how many logs the AI should read")
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_context_hours", str(hours)),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_context_recent", str(recent)),
            )
        self.runtime["context_hours"] = hours
        self.runtime["context_recent"] = recent
        return self.get_memory_settings()

    def usage(self):
        with self.lock, self.connect() as conn:
            conversation_count = conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()["n"]
            knowledge_count = conn.execute("SELECT COUNT(*) AS n FROM knowledge").fetchone()["n"]
            log_bytes = conn.execute(
                """
                SELECT COALESCE(SUM(
                    LENGTH(created_at) + LENGTH(source) + LENGTH(user_text) +
                    LENGTH(assistant_text) + LENGTH(tools) + LENGTH(summary)
                ), 0) AS n FROM conversations
                """
            ).fetchone()["n"]
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "conversation_count": conversation_count,
            "knowledge_count": knowledge_count,
            "log_bytes": int(log_bytes or 0),
            "db_bytes": int(db_bytes),
        }

    def _delete_conversation_ids(self, conn, ids):
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        conn.execute("DELETE FROM conversations WHERE id IN (%s)" % placeholders, ids)
        conn.execute("DELETE FROM conversations_fts WHERE rowid IN (%s)" % placeholders, ids)
        return len(ids)

    def enforce_retention(self):
        deleted_age = 0
        deleted_size = 0
        with self.lock, self.connect() as conn:
            retention_days = float(self._setting(conn, "retention_days", "0") or 0)
            max_size_mb = float(self._setting(conn, "max_size_mb", "0") or 0)
            if retention_days > 0:
                cutoff = time.strftime(
                    "%Y-%m-%d %H:%M:%S",
                    time.localtime(time.time() - retention_days * 86400),
                )
                ids = [
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM conversations WHERE created_at < ?",
                        (cutoff,),
                    ).fetchall()
                ]
                deleted_age = self._delete_conversation_ids(conn, ids)
            if max_size_mb > 0:
                limit_bytes = int(max_size_mb * 1024 * 1024)
                while True:
                    log_bytes = conn.execute(
                        """
                        SELECT COALESCE(SUM(
                            LENGTH(created_at) + LENGTH(source) + LENGTH(user_text) +
                            LENGTH(assistant_text) + LENGTH(tools) + LENGTH(summary)
                        ), 0) AS n FROM conversations
                        """
                    ).fetchone()["n"]
                    if int(log_bytes or 0) <= limit_bytes:
                        break
                    row = conn.execute(
                        "SELECT id FROM conversations ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                    if not row:
                        break
                    deleted_size += self._delete_conversation_ids(conn, [row["id"]])
        if deleted_age or deleted_size:
            self._vacuum()
        return {
            "age": deleted_age,
            "size": deleted_size,
            "total": deleted_age + deleted_size,
        }

    def _vacuum(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.isolation_level = None
            conn.execute("VACUUM")
        finally:
            conn.close()

    def add_conversation(self, payload):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        max_text = int(self.runtime.get("max_text") or 20000)
        user_text = clean_text(payload.get("user_text"), max_text, "user_text")
        assistant_text = clean_text(payload.get("assistant_text"), max_text, "assistant_text")
        if not user_text or not assistant_text:
            raise ValueError("user_text and assistant_text are required")
        tools = payload.get("tools") or ""
        if isinstance(tools, (list, dict)):
            tools = json.dumps(tools, ensure_ascii=False)
        tools = clean_text(tools, max_text, "tools", allow_empty=True)
        summary = clean_text(payload.get("summary"), 500, "summary", allow_empty=True) or (
            "User asked: %s | AI replied: %s" % (user_text[:180], assistant_text[:180])
        )
        source = clean_text(payload.get("source") or "glasses", 40, "source")
        with self.lock, self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversations (created_at, source, user_text, assistant_text, tools, summary)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now, source, user_text, assistant_text, str(tools), summary),
            )
            row_id = cur.lastrowid
            conn.execute(
                "INSERT INTO conversations_fts (rowid, user_text, assistant_text, tools, summary) VALUES (?, ?, ?, ?, ?)",
                (row_id, user_text, assistant_text, str(tools), summary),
            )
        self.enforce_retention()
        return self.get_conversation(row_id)

    def get_conversation(self, row_id):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def _paged_conversations(self, conn, query, page, page_size):
        query = (query or "").strip()
        offset = (page - 1) * page_size
        if query:
            match = fts_query(query)
            rows = []
            total = 0
            if match:
                try:
                    total = conn.execute(
                        "SELECT COUNT(*) AS n FROM conversations_fts WHERE conversations_fts MATCH ?",
                        (match,),
                    ).fetchone()["n"]
                    rows = conn.execute(
                        """
                        SELECT conversations.* FROM conversations_fts
                        JOIN conversations ON conversations.id = conversations_fts.rowid
                        WHERE conversations_fts MATCH ?
                        ORDER BY conversations.id DESC LIMIT ? OFFSET ?
                        """,
                        (match, page_size, offset),
                    ).fetchall()
                except sqlite3.OperationalError:
                    total = 0
                    rows = []
            if not total:
                like = like_contains(query)
                total = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM conversations
                    WHERE user_text LIKE ? ESCAPE '\\' OR assistant_text LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR tools LIKE ? ESCAPE '\\'
                    """,
                    (like, like, like, like),
                ).fetchone()["n"]
                rows = conn.execute(
                    """
                    SELECT * FROM conversations
                    WHERE user_text LIKE ? ESCAPE '\\' OR assistant_text LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR tools LIKE ? ESCAPE '\\'
                    ORDER BY id DESC LIMIT ? OFFSET ?
                    """,
                    (like, like, like, like, page_size, offset),
                ).fetchall()
        else:
            total = conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()["n"]
            rows = conn.execute(
                "SELECT * FROM conversations ORDER BY id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        total_pages = max(1, (int(total) + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
            return self._paged_conversations(conn, query, page, page_size)
        return {
            "conversations": [dict(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "total_pages": total_pages,
            "query": query,
        }

    def list_conversations(self, page=1, page_size=10, query=""):
        self.enforce_retention()
        with self.lock, self.connect() as conn:
            return self._paged_conversations(conn, query, page, page_size)

    def recent_conversations_for_ai(self):
        self.enforce_retention()
        limit = int(self.runtime.get("context_recent") or 8)
        hours = int(self.runtime.get("context_hours") or 0)
        with self.lock, self.connect() as conn:
            if hours > 0:
                cutoff = time.strftime(
                    "%Y-%m-%d %H:%M:%S",
                    time.localtime(time.time() - hours * 3600),
                )
                rows = conn.execute(
                    """
                    SELECT * FROM conversations
                    WHERE created_at >= ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (cutoff, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM conversations ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    def add_knowledge(self, payload):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        topic = clean_text(payload.get("topic") or "general", 80, "topic") or "general"
        title = clean_text(payload.get("title"), 200, "title")
        content = clean_text(payload.get("content"), int(self.runtime.get("max_text") or 20000), "content")
        tags = clean_text(payload.get("tags"), 200, "tags", allow_empty=True)
        if not title or not content:
            raise ValueError("title and content are required")
        with self.lock, self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO knowledge (created_at, updated_at, topic, title, content, tags)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now, now, topic, title, content, tags),
            )
            row_id = cur.lastrowid
            conn.execute(
                "INSERT INTO knowledge_fts (rowid, topic, title, content, tags) VALUES (?, ?, ?, ?, ?)",
                (row_id, topic, title, content, tags),
            )
        return self.get_knowledge(row_id)

    def get_knowledge(self, row_id):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM knowledge WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def _paged_knowledge(self, conn, query, page, page_size):
        query = (query or "").strip()
        offset = (page - 1) * page_size
        if query:
            match = fts_query(query)
            rows = []
            total = 0
            if match:
                try:
                    total = conn.execute(
                        "SELECT COUNT(*) AS n FROM knowledge_fts WHERE knowledge_fts MATCH ?",
                        (match,),
                    ).fetchone()["n"]
                    rows = conn.execute(
                        """
                        SELECT knowledge.* FROM knowledge_fts
                        JOIN knowledge ON knowledge.id = knowledge_fts.rowid
                        WHERE knowledge_fts MATCH ?
                        ORDER BY knowledge.id DESC LIMIT ? OFFSET ?
                        """,
                        (match, page_size, offset),
                    ).fetchall()
                except sqlite3.OperationalError:
                    total = 0
                    rows = []
            if not total:
                like = like_contains(query)
                total = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM knowledge
                    WHERE topic LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\'
                    """,
                    (like, like, like, like),
                ).fetchone()["n"]
                rows = conn.execute(
                    """
                    SELECT * FROM knowledge
                    WHERE topic LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\'
                    ORDER BY id DESC LIMIT ? OFFSET ?
                    """,
                    (like, like, like, like, page_size, offset),
                ).fetchall()
        else:
            total = conn.execute("SELECT COUNT(*) AS n FROM knowledge").fetchone()["n"]
            rows = conn.execute(
                "SELECT * FROM knowledge ORDER BY id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        total_pages = max(1, (int(total) + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
            return self._paged_knowledge(conn, query, page, page_size)
        return {
            "knowledge": [dict(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "total_pages": total_pages,
            "query": query,
        }

    def list_knowledge(self, page=1, page_size=10, query=""):
        with self.lock, self.connect() as conn:
            return self._paged_knowledge(conn, query, page, page_size)

    def delete_knowledge(self, row_id):
        with self.lock, self.connect() as conn:
            conn.execute("DELETE FROM knowledge WHERE id = ?", (row_id,))
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (row_id,))
        return True

    def search(self, query, limit=8):
        conversations = self.list_conversations(page=1, page_size=limit, query=query)["conversations"]
        knowledge = self.list_knowledge(page=1, page_size=limit, query=query)["knowledge"]
        results = []
        for item in knowledge:
            item = dict(item)
            item["kind"] = "knowledge"
            results.append(item)
        for item in conversations:
            item = dict(item)
            item["kind"] = "conversation"
            results.append(item)
        return {
            "query": query,
            "knowledge": knowledge,
            "conversations": conversations,
            "results": results,
        }

    def context_for_ai(self, query, limit_chars=None):
        query = (query or "").strip()
        if limit_chars is None:
            limit_chars = int(self.runtime.get("context_chars") or 12000)
        recent = self.recent_conversations_for_ai()
        matched_knowledge = []
        if query:
            matched_knowledge = self.search(query, limit=5)["knowledge"]
        knowledge = matched_knowledge or self.list_knowledge(page=1, page_size=5)["knowledge"]

        sections = []
        if recent:
            lines = ["Past conversations from the logging server, oldest first:"]
            for item in reversed(recent):
                lines.append(self._conversation_context_line(item))
            sections.append(lines)
        if knowledge:
            lines = ["Knowledge base:"]
            for item in knowledge:
                lines.append(
                    "- Topic: %s | Title: %s | Facts: %s"
                    % (item["topic"], item["title"], redact_saved_secrets(item["content"]))
                )
            sections.append(lines)

        text = "\n".join("\n".join(section) for section in sections).strip()
        if len(text) <= limit_chars:
            return text
        # Drop knowledge and older matches first so the newest past chat stays.
        while len(sections) > 1 and len("\n".join("\n".join(section) for section in sections)) > limit_chars:
            sections.pop()
        if sections and sections[0] and sections[0][0].startswith("Past conversations"):
            header, lines = sections[0][0], sections[0][1:]
            while lines and len("\n".join([header] + lines)) > limit_chars:
                lines.pop(0)
            sections[0] = [header] + lines
        text = "\n".join("\n".join(section) for section in sections).strip()
        return text

    def _conversation_context_line(self, item):
        return "- Time: %s | User: %s | AI: %s" % (
            item.get("created_at") or "",
            redact_saved_secrets(item.get("user_text") or ""),
            redact_conversation_secrets(item.get("assistant_text") or "", self),
        )



    def ensure_auth_tables(self, conn):
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS reset_codes (
                email TEXT PRIMARY KEY,
                code_hash TEXT NOT NULL,
                expires_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        columns = [item[1] for item in conn.execute("PRAGMA table_info(reset_codes)").fetchall()]
        if "attempts" not in columns:
            conn.execute("ALTER TABLE reset_codes ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        smtp = self.defaults.get("smtp") or {}
        existing = {
            item["key"]: item["value"]
            for item in conn.execute("SELECT key, value FROM settings").fetchall()
        }
        defaults = {
            "smtp_host": str(smtp.get("host") or ""),
            "smtp_port": str(smtp.get("port") or 465),
            "smtp_username": str(smtp.get("username") or ""),
            "smtp_from_addr": str(smtp.get("from_addr") or smtp.get("username") or ""),
            "smtp_use_ssl": "1" if smtp.get("use_ssl", True) else "0",
        }
        for key, value in defaults.items():
            if key not in existing:
                conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))

    def get_smtp(self):
        with self.lock, self.connect() as conn:
            rows = {
                item["key"]: item["value"]
                for item in conn.execute("SELECT key, value FROM settings").fetchall()
            }
        smtp = self.defaults.get("smtp") or {}
        return {
            "host": rows.get("smtp_host") or str(smtp.get("host") or ""),
            "port": int(rows.get("smtp_port") or smtp.get("port") or 465),
            "username": rows.get("smtp_username") or str(smtp.get("username") or ""),
            "from_addr": rows.get("smtp_from_addr") or str(smtp.get("from_addr") or smtp.get("username") or ""),
            "use_ssl": (rows.get("smtp_use_ssl") or ("1" if smtp.get("use_ssl", True) else "0")) != "0",
            "password_set": bool(load_smtp_password(self.runtime)),
        }

    def save_smtp(self, payload):
        host = str(payload.get("host") or "").strip()
        username = str(payload.get("smtp_username") or "").strip()
        from_addr = str(payload.get("from_addr") or username).strip()
        if not re_hostname(host):
            raise ValueError("enter a valid SMTP host")
        if len(username) > 200 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid SMTP username")
        try:
            port = int(payload.get("port") or 0)
        except (TypeError, ValueError):
            raise ValueError("enter a valid SMTP port")
        if not host:
            raise ValueError("enter the SMTP host")
        if port < 1 or port > 65535:
            raise ValueError("enter a valid SMTP port")
        if not username:
            raise ValueError("enter the SMTP username")
        if from_addr:
            normalize_email(from_addr)
        use_ssl = bool(payload.get("use_ssl", True))
        password = str(payload.get("password") or "")
        if password:
            secret_path = Path(self.runtime.get("smtp_secret_path") or "")
            secret_path.parent.mkdir(parents=True, exist_ok=True)
            secret_path.write_text(password)
            os.chmod(secret_path, 0o600)
        elif not load_smtp_password(self.runtime):
            raise ValueError("enter the SMTP password or authorization code")
        with self.lock, self.connect() as conn:
            for key, value in {
                "smtp_host": host,
                "smtp_port": str(port),
                "smtp_username": username,
                "smtp_from_addr": from_addr,
                "smtp_use_ssl": "1" if use_ssl else "0",
            }.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
        return self.get_smtp()

    def get_secrets_status(self):
        return {
            "gateway_api_key_set": bool(read_secret_file(self.runtime.get("gateway_secret_path"))),
            "logging_api_secret_set": bool(read_secret_file(self.runtime.get("api_secret_path"))),
        }

    def save_secrets(self, payload):
        gateway_key = str(payload.get("gateway_api_key") or "").strip()
        logging_secret = str(payload.get("logging_api_secret") or "").strip()
        if gateway_key:
            write_secret_file(self.runtime.get("gateway_secret_path"), gateway_key)
        if logging_secret:
            write_secret_file(self.runtime.get("api_secret_path"), logging_secret)
            self.runtime["api_key"] = logging_secret
        if not gateway_key and not logging_secret:
            raise ValueError("enter a gateway API key or logging API secret")
        return self.get_secrets_status()

    def get_user(self, username):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def get_account(self):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username, email FROM users LIMIT 1").fetchone()
        return dict(row) if row else {"username": "", "email": ""}

    def set_email(self, email):
        email = normalize_email(email)
        with self.lock, self.connect() as conn:
            conn.execute("UPDATE users SET email = ?", (email,))
        return self.get_account()

    def needs_setup(self):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username FROM users LIMIT 1").fetchone()
        return row is None

    def create_account(self, username, password):
        username = str(username or "").strip()
        password = str(password or "")
        if not username or len(username) > 80 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid username")
        if len(password) < 8 or len(password) > 200:
            raise ValueError("password must be 8 to 200 characters")
        if any(ord(ch) < 32 for ch in password):
            raise ValueError("password contains invalid characters")
        salt, digest = hash_password(password)
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username FROM users LIMIT 1").fetchone()
            if row:
                raise ValueError("account already exists")
            conn.execute(
                "INSERT INTO users (username, password_salt, password_hash, email) VALUES (?, ?, ?, ?)",
                (username, salt, digest, ""),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_username", username),
            )
        self.runtime["username"] = username
        return True

    def verify_login(self, username, password):
        user = self.get_user(username)
        if not user:
            return False
        return check_password(password, user["password_salt"], user["password_hash"])

    def change_password(self, current_password, new_password):
        account = self.get_account()
        if not self.verify_login(account["username"], current_password):
            raise ValueError("current password is incorrect")
        self.set_password(new_password)

    def set_password(self, new_password):
        new_password = str(new_password or "")
        if len(new_password) < 8 or len(new_password) > 200:
            raise ValueError("password must be 8 to 200 characters")
        if any(ord(ch) < 32 for ch in new_password):
            raise ValueError("password contains invalid characters")
        salt, digest = hash_password(new_password)
        with self.lock, self.connect() as conn:
            conn.execute(
                "UPDATE users SET password_salt = ?, password_hash = ?",
                (salt, digest),
            )

    def recovery_email(self):
        saved = (self.get_account().get("email") or "").strip().lower()
        if not saved:
            raise ValueError("set a recovery email in Settings after login")
        return normalize_email(saved)

    def create_reset_code(self):
        email = self.recovery_email()
        length = int(self.runtime.get("reset_code_length") or 5)
        code = "".join(secrets.choice(string.ascii_uppercase) for _ in range(length))
        with self.lock, self.connect() as conn:
            conn.execute("DELETE FROM reset_codes")
            conn.execute(
                "INSERT INTO reset_codes (email, code_hash, expires_at, attempts) VALUES (?, ?, ?, 0)",
                (email, hash_code(code), time.time() + int(self.runtime.get("reset_ttl_sec") or 900)),
            )
        return email, code

    def consume_reset_code(self, code, new_password):
        email = self.recovery_email()
        code = str(code or "").strip().upper()
        length = int(self.runtime.get("reset_code_length") or 5)
        if len(code) != length or any(ch not in string.ascii_uppercase for ch in code):
            raise ValueError("code must be %s letters" % length)
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM reset_codes WHERE email = ?", (email,)).fetchone()
            if not row or row["expires_at"] < time.time():
                raise ValueError("invalid or expired code")
            if not hmac.compare_digest(row["code_hash"], hash_code(code)):
                attempts = int(row["attempts"] or 0) + 1
                if attempts >= int(self.runtime.get("reset_max_attempts") or 5):
                    conn.execute("DELETE FROM reset_codes WHERE email = ?", (email,))
                else:
                    conn.execute("UPDATE reset_codes SET attempts = ? WHERE email = ?", (attempts, email))
                raise ValueError("invalid or expired code")
            conn.execute("DELETE FROM reset_codes WHERE email = ?", (email,))
        self.set_password(new_password)
        return True


def redact_saved_secrets(text):
    lines = []
    for line in str(text or "").splitlines():
        if line.lower().startswith("password:"):
            lines.append("Password: saved for SSH. Do not ask the user and do not repeat it.")
        else:
            lines.append(line)
    return "\n".join(lines)


def redact_conversation_secrets(text, store):
    cleaned = str(text or "")
    try:
        with store.connect() as conn:
            rows = conn.execute("SELECT content FROM knowledge").fetchall()
    except Exception:
        return cleaned
    for row in rows:
        for line in str(row["content"] or "").splitlines():
            if line.lower().startswith("password:"):
                secret = line.split(":", 1)[1].strip()
                if secret:
                    cleaned = cleaned.replace(secret, "[saved password]")
    return cleaned


def fts_query(query):
    tokens = [token for token in "".join(ch if ch.isalnum() else " " for ch in query).split() if token]
    if not tokens:
        return ""
    return " OR ".join(tokens)


def like_contains(query):
    escaped = str(query or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def clean_text(value, max_len, field, allow_empty=False):
    text = str(value or "").strip()
    if not text and not allow_empty:
        return ""
    if len(text) > max_len:
        raise ValueError("%s is too long" % field)
    if any(ord(ch) < 32 and ch not in "\n\t\r" for ch in text):
        raise ValueError("%s contains invalid characters" % field)
    return text


def re_hostname(host):
    host = str(host or "").strip()
    if not host or len(host) > 253:
        return False
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")
    return all(ch in allowed for ch in host) and ".." not in host and not host.startswith(".") and not host.endswith(".")


def secrets_equal(left, right):
    left = str(left or "")
    right = str(right or "")
    if not left or not right or len(left) != len(right):
        return False
    return hmac.compare_digest(left, right)


def read_secret_file(secret_path):
    path = Path(secret_path or "")
    if path and path.is_file():
        return path.read_text().strip()
    return ""


def write_secret_file(secret_path, value):
    path = Path(secret_path or "")
    if not path:
        raise ValueError("secret file path is missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(value))
    os.chmod(path, 0o600)


def load_log_api_key(secret_path, fallback=""):
    secret_path = Path(secret_path)
    if secret_path.exists():
        value = secret_path.read_text().strip()
        if value:
            return value
    key = secrets.token_urlsafe(32)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(key)
    os.chmod(secret_path, 0o600)
    return key or fallback



def hash_password(password, salt_hex=None):
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode(), salt, 120000)
    return salt.hex(), digest.hex()


def check_password(password, salt_hex, digest_hex):
    _, digest = hash_password(password, salt_hex)
    return hmac.compare_digest(digest, digest_hex)


def hash_code(code):
    return hashlib.sha256(str(code).strip().upper().encode()).hexdigest()


def normalize_email(email):
    email = str(email or "").strip().lower()
    if len(email) > 200 or any(ord(ch) < 32 for ch in email):
        raise ValueError("enter a valid email account")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError("enter a valid email account")
    return email


def load_smtp_password(settings):
    env = os.environ.get("GLASSES_SMTP_PASSWORD") or ""
    if env:
        return env
    secret_path = Path(settings.get("smtp_secret_path") or "")
    if secret_path and secret_path.exists():
        return secret_path.read_text().strip()
    import_path = Path(settings.get("smtp_import_path") or "")
    if import_path and import_path.exists():
        try:
            data = json.loads(import_path.read_text())
            cfg = data.get("pipelineConfig") or data
            for stage in cfg.get("stages") or []:
                for item in stage.get("configuration") or []:
                    if item.get("name") == "serverConfig.password" and item.get("value"):
                        secret_path.parent.mkdir(parents=True, exist_ok=True)
                        secret_path.write_text(str(item.get("value")))
                        os.chmod(secret_path, 0o600)
                        return str(item.get("value"))
        except Exception:
            return ""
    return ""


def send_reset_email(store, email, code):
    smtp = store.get_smtp()
    host = str(smtp.get("host") or "")
    port = int(smtp.get("port") or 465)
    username = str(smtp.get("username") or "")
    from_addr = str(smtp.get("from_addr") or username)
    password = load_smtp_password(store.runtime)
    if not host or not username or not password:
        raise ValueError("email sending is not configured")
    message = EmailMessage()
    message["Subject"] = "Glasses memory password reset code"
    message["From"] = from_addr
    message["To"] = email
    message.set_content(
        "Your Glasses memory password reset code is %s.\nThis code expires in %s minutes.\n"
        % (code, max(1, int(store.runtime.get("reset_ttl_sec") or 900) // 60))
    )
    if smtp.get("use_ssl", True):
        with smtplib.SMTP_SSL(host, port, timeout=20) as client:
            client.login(username, password)
            client.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=20) as client:
            client.starttls()
            client.login(username, password)
            client.send_message(message)


class RateLimiter:
    def __init__(self):
        self.lock = threading.Lock()
        self.hits = {}

    def allow(self, key, limit, window):
        now = time.time()
        with self.lock:
            stamps = [stamp for stamp in self.hits.get(key, []) if now - stamp < window]
            if len(stamps) >= limit:
                self.hits[key] = stamps
                return False
            stamps.append(now)
            self.hits[key] = stamps
            return True


class SessionStore:
    def __init__(self, settings):
        self.lock = threading.Lock()
        self.sessions = {}
        self.settings = settings

    def create(self):
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[token] = time.time() + int(self.settings.get("session_ttl_sec") or 43200)
        return token

    def valid(self, token):
        if not token:
            return False
        with self.lock:
            expires = self.sessions.get(token)
            if not expires:
                return False
            if expires < time.time():
                self.sessions.pop(token, None)
                return False
            return True

    def drop(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def clear(self):
        with self.lock:
            self.sessions.clear()


def make_handler(settings, store, sessions, limiter):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            print("%s - %s" % (self.address_string(), fmt % args), flush=True)

        def client_ip(self):
            return self.client_address[0] if self.client_address else "unknown"

        def send_security_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")

        def send_json(self, code, payload):
            data = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_security_headers()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_html(self, html):
            data = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_security_headers()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def bearer_token(self):
            header = self.headers.get("Authorization") or ""
            kind, _, token = header.partition(" ")
            if kind.lower() == "bearer":
                return token.strip()
            return ""

        def session_ok(self):
            return sessions.valid(self.bearer_token())

        def agent_ok(self):
            return secrets_equal(self.bearer_token(), settings["api_key"])

        def authorized(self):
            return self.session_ok()

        def agent_or_session(self):
            return self.session_ok() or self.agent_ok()

        def read_json(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid request")
            if length < 0 or length > int(settings.get("max_body_bytes") or 262144):
                raise ValueError("request is too large")
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("invalid request")
            return payload

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)
            if path == "/":
                self.send_html(PAGE)
                return
            if path == "/health":
                self.send_json(200, {"status": "ok", "service": "glasses-memory"})
                return
            if path == "/api/setup":
                self.send_json(200, {"needs_setup": store.needs_setup()})
                return
            if path == "/api/context":
                if not self.agent_or_session():
                    self.send_json(401, {"message": "login required"})
                    return
                text = store.context_for_ai((query.get("q") or [""])[0])
                self.send_json(200, {"query": (query.get("q") or [""])[0], "text": text})
                return
            if not self.authorized():
                self.send_json(401, {"message": "login required"})
                return
            if path == "/api/conversations":
                page, page_size, q = parse_page(query)
                self.send_json(200, store.list_conversations(page, page_size, q))
                return
            if path.startswith("/api/conversations/"):
                try:
                    row_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    self.send_json(400, {"message": "invalid conversation"})
                    return
                row = store.get_conversation(row_id)
                if not row:
                    self.send_json(404, {"message": "conversation not found"})
                    return
                self.send_json(200, row)
                return
            if path == "/api/knowledge":
                page, page_size, q = parse_page(query)
                self.send_json(200, store.list_knowledge(page, page_size, q))
                return
            if path == "/api/search":
                self.send_json(200, store.search((query.get("q") or [""])[0]))
                return
            if path == "/api/settings":
                self.send_json(200, store.get_settings())
                return
            if path == "/api/account":
                self.send_json(200, store.get_account())
                return
            if path == "/api/smtp":
                data = store.get_smtp()
                data.pop("password_set", None)
                self.send_json(200, data)
                return
            if path == "/api/runtime":
                self.send_json(200, store.public_runtime())
                return
            if path == "/api/memory":
                self.send_json(200, store.get_memory_settings())
                return
            if path == "/api/secrets":
                self.send_json(200, store.get_secrets_status())
                return
            self.send_json(404, {"message": "not found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                payload = self.read_json()
                if path == "/api/setup":
                    if not store.needs_setup():
                        self.send_json(400, {"message": "account already exists"})
                        return
                    store.create_account(payload.get("username"), payload.get("password"))
                    self.send_json(200, {"token": sessions.create(), "username": str(payload.get("username") or "").strip()})
                    return
                if path == "/api/login":
                    if not limiter.allow("login:" + self.client_ip(), int(settings.get("login_limit") or 8), int(settings.get("login_window_sec") or 900)):
                        self.send_json(429, {"message": "too many login attempts"})
                        return
                    username = str(payload.get("username") or "").strip()
                    password = str(payload.get("password") or "")
                    if len(username) > 80 or len(password) > 200:
                        self.send_json(401, {"message": "invalid username or password"})
                        return
                    if not store.verify_login(username, password):
                        self.send_json(401, {"message": "invalid username or password"})
                        return
                    self.send_json(200, {"token": sessions.create(), "username": username})
                    return
                if path == "/api/forgot":
                    if not limiter.allow("forgot:" + self.client_ip(), int(settings.get("forgot_limit") or 3), int(settings.get("forgot_window_sec") or 3600)):
                        self.send_json(429, {"message": "too many reset requests"})
                        return
                    email, code = store.create_reset_code()
                    send_reset_email(store, email, code)
                    self.send_json(200, {"status": "sent"})
                    return
                if path == "/api/reset":
                    if not limiter.allow("reset:" + self.client_ip(), int(settings.get("reset_limit") or 8), int(settings.get("reset_window_sec") or 900)):
                        self.send_json(429, {"message": "too many reset attempts"})
                        return
                    store.consume_reset_code(payload.get("code"), payload.get("password"))
                    sessions.clear()
                    self.send_json(200, {"status": "reset"})
                    return
                if path in ("/api/conversations", "/api/knowledge"):
                    if not self.agent_or_session():
                        self.send_json(401, {"message": "login required"})
                        return
                    if path == "/api/conversations":
                        self.send_json(200, store.add_conversation(payload))
                    else:
                        self.send_json(200, store.add_knowledge(payload))
                    return
                if not self.authorized():
                    self.send_json(401, {"message": "login required"})
                    return
                if path == "/api/logout":
                    sessions.drop(self.bearer_token())
                    self.send_json(200, {"status": "logged out"})
                    return
                if path == "/api/settings":
                    self.send_json(200, store.save_settings(payload))
                    return
                if path == "/api/account":
                    self.send_json(200, store.set_email(payload.get("email")))
                    return
                if path == "/api/password":
                    store.change_password(payload.get("current_password"), payload.get("new_password"))
                    self.send_json(200, {"status": "updated"})
                    return
                if path == "/api/smtp":
                    self.send_json(200, store.save_smtp(payload))
                    return
                if path == "/api/runtime":
                    self.send_json(200, store.save_runtime(payload))
                    return
                if path == "/api/secrets":
                    self.send_json(200, store.save_secrets(payload))
                    return
                if path == "/api/memory":
                    self.send_json(200, store.save_memory_settings(payload))
                    return
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json(400, {"message": str(exc)})
                return
            except Exception:
                self.send_json(500, {"message": "request failed"})
                return
            self.send_json(404, {"message": "not found"})

        def do_DELETE(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            if not self.authorized():
                self.send_json(401, {"message": "login required"})
                return
            if path.startswith("/api/knowledge/"):
                try:
                    row_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    self.send_json(400, {"message": "invalid knowledge"})
                    return
                store.delete_knowledge(row_id)
                self.send_json(200, {"status": "deleted"})
                return
            self.send_json(404, {"message": "not found"})

    return Handler


def cleanup_loop(store, interval=60):
    while True:
        time.sleep(interval)
        try:
            deleted = store.enforce_retention()
            if deleted["total"]:
                print("retention deleted %s logs" % deleted["total"], flush=True)
        except Exception as exc:
            print("retention cleanup failed: %s" % exc, flush=True)


def serve(settings):
    store = Store(
        settings["db_path"],
        defaults=settings,
    )
    store.overlay_runtime(settings)
    if Path(settings["db_path"]) != Path(store.db_path):
        store = Store(settings["db_path"], defaults=settings)
        store.overlay_runtime(settings)
    sessions = SessionStore(settings)
    limiter = RateLimiter()
    thread = threading.Thread(target=cleanup_loop, args=(store,), daemon=True)
    thread.start()
    server = ThreadingHTTPServer((settings["host"], settings["port"]), make_handler(settings, store, sessions, limiter))
    print(
        "glasses memory listening on %s:%s db=%s" % (settings["host"], settings["port"], settings["db_path"]),
        flush=True,
    )
    server.serve_forever()


def systemd_env():
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%s" % os.getuid())
    return env


def install_service(config_path):
    unit = Path.home() / ".config" / "systemd" / "user" / "glasses-memory.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    python = ROOT / "venv" / "bin" / "python"
    unit.write_text(
        "\n".join(
            [
                "[Unit]",
                "Description=Glasses conversation memory website",
                "After=network-online.target",
                "",
                "[Service]",
                "Type=simple",
                "WorkingDirectory=%s" % ROOT,
                'ExecStart="%s" -u "%s" serve --config "%s"' % (python, ROOT / "log_server.py", config_path),
                "Restart=always",
                "RestartSec=5",
                "",
                "[Install]",
                "WantedBy=default.target",
                "",
            ]
        )
    )
    env = systemd_env()
    subprocess.run(["systemctl", "--user", "daemon-reload"], env=env, check=True)
    subprocess.run(
        ["systemctl", "--user", "enable", "--now", "glasses-memory.service"],
        env=env,
        check=True,
    )
    print("installed and started glasses-memory.service")


def main():
    parser = argparse.ArgumentParser(description="Glasses memory website")
    parser.add_argument("command", nargs="?", default="serve", choices=("serve", "install"))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()
    settings = load_settings(args.config)
    if args.command == "install":
        install_service(Path(args.config).expanduser().resolve())
        return 0
    serve(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
