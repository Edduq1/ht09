/**
 * EMPRESOFT PERU S.A.C. — Lógica de interfaz y Centro de Asistencia
 * Integración con memoria conversacional real (Microsoft Foundry) e historial persistente (SQLite).
 */
(function () {
  "use strict";

  const THEME_STORAGE_KEY = "empresoft-theme";
  const VALID_THEMES = new Set(["light", "dark", "system"]);
  const MAX_MESSAGE_LENGTH = 4000;

  /* ========================================================================
     1. GESTOR DE APARIENCIA (Claro / Oscuro / Sistema)
     ======================================================================== */
  const ThemeManager = {
    mediaQuery: window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null,

    getPreference() {
      try {
        const stored = localStorage.getItem(THEME_STORAGE_KEY);
        return VALID_THEMES.has(stored) ? stored : "system";
      } catch {
        return "system";
      }
    },

    resolveTheme(preference) {
      if (preference === "system") {
        return this.mediaQuery && this.mediaQuery.matches ? "dark" : "light";
      }
      return preference === "dark" ? "dark" : "light";
    },

    apply(preference) {
      const validPref = VALID_THEMES.has(preference) ? preference : "system";
      const resolved = this.resolveTheme(validPref);

      document.documentElement.dataset.theme = resolved;
      document.documentElement.dataset.themePreference = validPref;

      try {
        localStorage.setItem(THEME_STORAGE_KEY, validPref);
      } catch {
        // Ignorar si el almacenamiento está restringido
      }

      document.querySelectorAll("[data-theme-option]").forEach((btn) => {
        const isSelected = btn.getAttribute("data-theme-option") === validPref;
        btn.setAttribute("aria-pressed", String(isSelected));
      });
    },

    init() {
      this.apply(this.getPreference());

      document.querySelectorAll("[data-theme-option]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const option = btn.getAttribute("data-theme-option");
          this.apply(option);
        });
      });

      if (this.mediaQuery) {
        const handleSystemChange = () => {
          if (this.getPreference() === "system") {
            this.apply("system");
          }
        };
        if (typeof this.mediaQuery.addEventListener === "function") {
          this.mediaQuery.addEventListener("change", handleSystemChange);
        } else if (typeof this.mediaQuery.addListener === "function") {
          this.mediaQuery.addListener(handleSystemChange);
        }
      }
    }
  };

  /* ========================================================================
     2. NAVEGACIÓN CORPORATIVA Y REVELADO DISCRETO (index.html)
     ======================================================================== */
  const NavigationController = {
    init() {
      const toggleBtn = document.getElementById("mobileMenuToggle");
      const drawer = document.getElementById("mobileDrawer");

      if (toggleBtn && drawer) {
        toggleBtn.addEventListener("click", () => {
          const isOpen = drawer.classList.toggle("is-open");
          drawer.hidden = !isOpen;
          toggleBtn.setAttribute("aria-expanded", String(isOpen));
        });

        drawer.querySelectorAll("a").forEach((link) => {
          link.addEventListener("click", () => {
            drawer.classList.remove("is-open");
            drawer.hidden = true;
            toggleBtn.setAttribute("aria-expanded", "false");
          });
        });
      }

      const revealEls = document.querySelectorAll(".reveal");
      if (revealEls.length > 0) {
        const prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (prefersReduced || !("IntersectionObserver" in window)) {
          revealEls.forEach((el) => el.classList.add("is-visible"));
        } else {
          const observer = new IntersectionObserver(
            (entries) => {
              entries.forEach((entry) => {
                if (entry.isIntersecting) {
                  entry.target.classList.add("is-visible");
                  observer.unobserve(entry.target);
                }
              });
            },
            { threshold: 0.12 }
          );
          revealEls.forEach((el) => observer.observe(el));
        }
      }
    }
  };

  /* ========================================================================
     3. RENDERIZADOR SEGURO DE MARKDOWN (Solo nodos DOM, sin innerHTML)
     ======================================================================== */
  const MarkdownRenderer = {
    appendInlineFormatted(parent, text) {
      const tokenRegex = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
      let lastIndex = 0;
      let match;

      while ((match = tokenRegex.exec(text)) !== null) {
        if (match.index > lastIndex) {
          parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
        }

        const token = match[0];
        if (token.startsWith("**") && token.endsWith("**")) {
          const strong = document.createElement("strong");
          strong.textContent = token.slice(2, -2);
          parent.appendChild(strong);
        } else if (token.startsWith("*") && token.endsWith("*")) {
          const em = document.createElement("em");
          em.textContent = token.slice(1, -1);
          parent.appendChild(em);
        } else if (token.startsWith("`") && token.endsWith("`")) {
          const code = document.createElement("code");
          code.textContent = token.slice(1, -1);
          parent.appendChild(code);
        }

        lastIndex = tokenRegex.lastIndex;
      }

      if (lastIndex < text.length) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex)));
      }
    },

    parseTableRow(line) {
      let row = line.trim();
      if (row.startsWith("|")) row = row.slice(1);
      if (row.endsWith("|")) row = row.slice(0, -1);
      return row.split("|").map((cell) => cell.trim());
    },

    isTableSeparator(line) {
      const trimmed = line.trim();
      if (!trimmed.includes("|") || !trimmed.includes("-")) {
        return false;
      }
      const cells = this.parseTableRow(trimmed);
      return cells.length > 0 && cells.every((cell) => /^:?-{2,}:?$/.test(cell));
    },

    isTableStart(lines, index) {
      if (index + 1 >= lines.length) return false;
      const headerLine = lines[index].trim();
      const sepLine = lines[index + 1].trim();
      return headerLine.includes("|") && this.isTableSeparator(sepLine);
    },

    render(markdownText) {
      const container = document.createElement("div");
      container.className = "markdown-body";

      const lines = String(markdownText || "").replace(/\r\n/g, "\n").split("\n");
      let i = 0;

      while (i < lines.length) {
        const line = lines[i];
        const trimmed = line.trim();

        if (!trimmed) {
          i += 1;
          continue;
        }

        if (trimmed.startsWith("```")) {
          const codeLines = [];
          i += 1;
          while (i < lines.length && !lines[i].trim().startsWith("```")) {
            codeLines.push(lines[i]);
            i += 1;
          }
          i += 1;
          const pre = document.createElement("pre");
          const code = document.createElement("code");
          code.textContent = codeLines.join("\n");
          pre.appendChild(code);
          container.appendChild(pre);
          continue;
        }

        if (this.isTableStart(lines, i)) {
          const headers = this.parseTableRow(lines[i]);
          i += 2;

          const tableWrap = document.createElement("div");
          tableWrap.className = "markdown-table-wrap";

          const table = document.createElement("table");
          const thead = document.createElement("thead");
          const headRow = document.createElement("tr");

          headers.forEach((cellText) => {
            const th = document.createElement("th");
            this.appendInlineFormatted(th, cellText);
            headRow.appendChild(th);
          });
          thead.appendChild(headRow);
          table.appendChild(thead);

          const tbody = document.createElement("tbody");
          while (i < lines.length && lines[i].trim() !== "" && lines[i].trim().includes("|")) {
            const rowCells = this.parseTableRow(lines[i]);
            const tr = document.createElement("tr");
            for (let c = 0; c < headers.length; c += 1) {
              const td = document.createElement("td");
              this.appendInlineFormatted(td, rowCells[c] || "");
              tr.appendChild(td);
            }
            tbody.appendChild(tr);
            i += 1;
          }
          table.appendChild(tbody);
          tableWrap.appendChild(table);
          container.appendChild(tableWrap);
          continue;
        }

        const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
        if (headingMatch) {
          const level = headingMatch[1].length;
          const heading = document.createElement("h" + level);
          this.appendInlineFormatted(heading, headingMatch[2]);
          container.appendChild(heading);
          i += 1;
          continue;
        }

        if (trimmed.startsWith("> ")) {
          const quote = document.createElement("blockquote");
          const quoteLines = [];
          while (i < lines.length && lines[i].trim().startsWith("> ")) {
            quoteLines.push(lines[i].trim().slice(2));
            i += 1;
          }
          this.appendInlineFormatted(quote, quoteLines.join(" "));
          container.appendChild(quote);
          continue;
        }

        if (/^[-*]\s+/.test(trimmed)) {
          const ul = document.createElement("ul");
          while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
            const li = document.createElement("li");
            this.appendInlineFormatted(li, lines[i].trim().replace(/^[-*]\s+/, ""));
            ul.appendChild(li);
            i += 1;
          }
          container.appendChild(ul);
          continue;
        }

        if (/^\d+\.\s+/.test(trimmed)) {
          const ol = document.createElement("ol");
          while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
            const li = document.createElement("li");
            this.appendInlineFormatted(li, lines[i].trim().replace(/^\d+\.\s+/, ""));
            ol.appendChild(li);
            i += 1;
          }
          container.appendChild(ol);
          continue;
        }

        const paraLines = [];
        while (
          i < lines.length &&
          lines[i].trim() !== "" &&
          !lines[i].trim().startsWith("```") &&
          !this.isTableStart(lines, i) &&
          !/^(#{1,4})\s+/.test(lines[i].trim()) &&
          !lines[i].trim().startsWith("> ") &&
          !/^[-*]\s+/.test(lines[i].trim()) &&
          !/^\d+\.\s+/.test(lines[i].trim())
        ) {
          paraLines.push(lines[i].trim());
          i += 1;
        }
        const p = document.createElement("p");
        this.appendInlineFormatted(p, paraLines.join(" "));
        container.appendChild(p);
      }

      return container;
    }
  };

  /* ========================================================================
     4. CLIENTE DE API FLASK
     ======================================================================== */
  const AssistantClient = {
    handleUnauthorized(response) {
      if (response && response.status === 401) {
        window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname + window.location.search);
        throw new Error("Se requiere iniciar sesión de demostración.");
      }
    },

    async fetchAgents() {
      const response = await fetch("/api/agents", {
        method: "GET",
        headers: { Accept: "application/json" }
      });
      this.handleUnauthorized(response);
      if (!response.ok) {
        throw new Error("No se pudo obtener la lista de asistentes.");
      }
      return response.json();
    },

    async fetchConversations() {
      const response = await fetch("/api/conversations", {
        method: "GET",
        headers: { Accept: "application/json" }
      });
      this.handleUnauthorized(response);
      if (!response.ok) {
        throw new Error("No se pudo recuperar el historial de conversaciones.");
      }
      const data = await response.json();
      return Array.isArray(data.conversations) ? data.conversations : [];
    },

    async createConversation(agentId) {
      const response = await fetch("/api/conversations", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json"
        },
        body: JSON.stringify({ agent: agentId })
      });
      this.handleUnauthorized(response);
      const data = await response.json();
      if (!response.ok || !data.conversation) {
        throw new Error(data.error || "No se pudo crear una nueva conversación.");
      }
      return data.conversation;
    },

    async fetchConversationDetail(conversationId) {
      const response = await fetch("/api/conversations/" + encodeURIComponent(conversationId), {
        method: "GET",
        headers: { Accept: "application/json" }
      });
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || "No se pudo cargar la conversación seleccionada.");
      }
      return data;
    },

    async sendMessage(agentId, message, conversationId, signal) {
      const body = {
        agent: agentId,
        message: message
      };
      if (conversationId) {
        body.conversation_id = conversationId;
      }

      const response = await fetch("/api/chat", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json"
        },
        body: JSON.stringify(body),
        signal: signal
      });
      this.handleUnauthorized(response);

      let payload = null;
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }

      if (!response.ok) {
        const errorMsg =
          payload && typeof payload.error === "string"
            ? payload.error
            : "Ocurrió un error al consultar al asistente.";
        const err = new Error(errorMsg);
        err.remoteUnavailable = Boolean(payload && payload.remote_unavailable);
        throw err;
      }

      if (!payload || typeof payload.reply !== "string") {
        throw new Error("La respuesta del servidor no tiene el formato esperado.");
      }

      return payload;
    },

    async endSession() {
      const response = await fetch("/api/session/end", {
        method: "POST",
        headers: { Accept: "application/json" }
      });
      if (!response.ok) {
        throw new Error("No se pudo finalizar la sesión local.");
      }
      return response.json();
    }
  };

  /* ========================================================================
     5. CONTROLADOR DEL CENTRO DE ASISTENCIA (chat.html)
     ======================================================================== */
  const SVG_NS = "http://www.w3.org/2000/svg";

  function createSvgIcon(kind) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "15");
    svg.setAttribute("height", "15");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.75");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");

    const addEl = (tag, attrs) => {
      const el = document.createElementNS(SVG_NS, tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      svg.appendChild(el);
    };

    if (kind === "terminal") {
      addEl("rect", { x: "2", y: "3", width: "20", height: "14", rx: "2" });
      addEl("path", { d: "M8 21h8M12 17v4M7 8l3 2.5L7 13M12 13h4" });
    } else if (kind === "clipboard") {
      addEl("path", { d: "M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2" });
      addEl("rect", { x: "9", y: "3", width: "6", height: "4", rx: "1" });
      addEl("path", { d: "M9 12h6M9 16h4" });
    } else if (kind === "package") {
      addEl("path", { d: "M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" });
      addEl("path", { d: "M3.3 7l8.7 5 8.7-5M12 22V12" });
    } else if (kind === "database") {
      addEl("ellipse", { cx: "12", cy: "5", rx: "9", ry: "3" });
      addEl("path", { d: "M3 5v14c0 1.66 4.03 3 9 3s9-1.34 9-3V5" });
      addEl("path", { d: "M3 12c0 1.66 4.03 3 9 3s9-1.34 9-3" });
    } else if (kind === "history") {
      addEl("path", { d: "M3 12a9 9 0 1 0 3-6.7L3 8" });
      addEl("path", { d: "M3 3v5h5" });
      addEl("path", { d: "M12 7v5l3 2" });
    } else {
      addEl("path", { d: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" });
      addEl("circle", { cx: "9", cy: "7", r: "4" });
      addEl("path", { d: "M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" });
    }

    return svg;
  }

  const AGENT_PROFILES = {
    agente1: {
      id: "agente1",
      name: "Empresoft RH",
      area: "Recursos Humanos",
      welcomeTitle: "Asistencia en Recursos Humanos",
      welcomeText:
        "Consulta lineamientos y procedimientos sobre permisos laborales, vacaciones, control de asistencia, emisión de constancias y orientación administrativa interna.",
      suggestionGroups: [
        {
          title: "Consultas sugeridas",
          icon: "users",
          items: [
            "¿Cómo solicito vacaciones?",
            "¿Cómo solicito una constancia de prácticas?",
            "¿Qué debo hacer si no puedo asistir al trabajo?"
          ]
        }
      ],
      capabilities: [
        { icon: "history", text: "Continúa tus conversaciones desde el historial." }
      ]
    },
    agente2: {
      id: "agente2",
      name: "Empresoft Support",
      area: "Soporte Técnico",
      welcomeTitle: "Asistencia técnica y soluciones empresariales",
      welcomeText:
        "Consulta procedimientos de soporte técnico, realiza seguimiento de incidencias y obtén información actualizada sobre productos tecnológicos, precios y disponibilidad.",
      suggestionGroups: [
        {
          title: "Soporte técnico",
          icon: "terminal",
          items: [
            "Mi sistema POS no registra ventas.",
            "¿Cómo reporto una incidencia?"
          ]
        },
        {
          title: "Seguimiento de incidencias",
          icon: "clipboard",
          items: [
            "¿Qué problemas técnicos siguen pendientes?",
            "¿Ya solucionaron el problema de acceso al ERP?"
          ]
        },
        {
          title: "Productos e inventario",
          icon: "package",
          items: [
            "¿Qué productos tecnológicos tienen disponibles?",
            "¿Cuánto cuesta una impresora térmica?",
            "¿Qué productos están agotados?"
          ]
        }
      ],
      capabilities: [
        { icon: "database", text: "Consultas de información empresarial actualizada." },
        { icon: "history", text: "Continúa tus conversaciones desde el historial." }
      ]
    }
  };

  function createEmptyAgentState() {
    return {
      activeConversationId: null,
      messages: [],
      pending: false,
      abortController: null,
      generation: 0
    };
  }

  const ChatController = {
    activeAgentId: "agente1",
    conversations: [],
    stateByAgent: {
      agente1: createEmptyAgentState(),
      agente2: createEmptyAgentState()
    },

    init() {
      this.chatMessagesEl = document.getElementById("chatMessages");
      this.chatFormEl = document.getElementById("chatForm");
      this.messageInputEl = document.getElementById("messageInput");
      this.sendBtnEl = document.getElementById("sendBtn");
      this.charCounterEl = document.getElementById("charCounter");
      this.chatErrorEl = document.getElementById("chatError");
      this.chatErrorTextEl = document.getElementById("chatErrorText");
      this.dismissErrorBtnEl = document.getElementById("dismissErrorBtn");
      this.activeAgentNameEl = document.getElementById("activeAgentName");
      this.activeAgentAreaEl = document.getElementById("activeAgentArea");
      this.newChatBtnEl = document.getElementById("newChatBtn");
      this.endSessionBtnEl = document.getElementById("endSessionBtn");
      this.historyListEl = document.getElementById("historyList");
      this.historyEmptyEl = document.getElementById("historyEmpty");
      this.sidebarEl = document.getElementById("chatSidebar");
      this.sidebarToggleBtnEl = document.getElementById("sidebarToggleBtn");

      if (!this.chatMessagesEl || !this.chatFormEl) {
        return;
      }

      const params = new URLSearchParams(window.location.search);
      const urlAgent = params.get("agent");
      if (urlAgent && AGENT_PROFILES[urlAgent]) {
        this.activeAgentId = urlAgent;
      }

      this.bindEvents();
      this.renderActiveAgent();
      this.bootstrapSessionData();
    },

    async bootstrapSessionData() {
      await Promise.all([
        this.syncAgentsFromApi(),
        this.loadPersistedConversations()
      ]);
    },

    async syncAgentsFromApi() {
      try {
        const agents = await AssistantClient.fetchAgents();
        if (Array.isArray(agents)) {
          agents.forEach((item) => {
            if (item && item.id && AGENT_PROFILES[item.id]) {
              if (item.name) AGENT_PROFILES[item.id].name = item.name;
              if (item.area) {
                AGENT_PROFILES[item.id].area =
                  item.area === "Soporte Tecnico" ? "Soporte Técnico" : item.area;
              }
            }
          });
          this.renderActiveAgent();
        }
      } catch {
        // Mantiene los perfiles locales si /api/agents no responde temporalmente
      }
    },

    async loadPersistedConversations() {
      try {
        const convs = await AssistantClient.fetchConversations();
        this.conversations = convs;

        // Asignar la conversación más reciente de cada agente si no tiene una activa aún
        for (const agentId of ["agente1", "agente2"]) {
          const state = this.stateByAgent[agentId];
          if (!state.activeConversationId) {
            const latest = convs.find((c) => c.agente_id === agentId);
            if (latest) {
              state.activeConversationId = latest.id;
            }
          }
        }

        const activeState = this.stateByAgent[this.activeAgentId];
        if (activeState.activeConversationId) {
          await this.loadConversationMessages(this.activeAgentId, activeState.activeConversationId);
        } else {
          this.renderActiveAgent();
        }
      } catch (err) {
        this.showError(err.message || "No se pudo cargar el historial persistente.");
      }
    },

    async loadConversationMessages(agentId, conversationId) {
      const state = this.stateByAgent[agentId];
      try {
        const detail = await AssistantClient.fetchConversationDetail(conversationId);
        state.activeConversationId = detail.conversation.id;
        state.messages = (detail.messages || []).map((m) => ({
          role: m.rol === "usuario" ? "user" : "assistant",
          content: m.contenido,
          fecha_envio: m.fecha_envio
        }));
        if (this.activeAgentId === agentId) {
          this.renderActiveAgent();
        }
      } catch (err) {
        if (this.activeAgentId === agentId) {
          this.showError(err.message || "No se pudo recuperar la conversación.");
        }
      }
    },

    bindEvents() {
      document.querySelectorAll("[data-agent-id]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const agentId = btn.getAttribute("data-agent-id");
          if (agentId && AGENT_PROFILES[agentId]) {
            this.selectAgent(agentId);
            this.closeMobileSidebar();
          }
        });
      });

      this.newChatBtnEl.addEventListener("click", () => {
        this.startNewConversation();
        this.closeMobileSidebar();
      });

      if (this.endSessionBtnEl) {
        this.endSessionBtnEl.addEventListener("click", () => {
          this.handleEndSession();
        });
      }

      this.dismissErrorBtnEl.addEventListener("click", () => {
        this.hideError();
      });

      this.messageInputEl.addEventListener("input", () => {
        this.updateCharCounter();
        this.autoResizeTextarea();
      });

      this.messageInputEl.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          this.handleSubmit();
        }
      });

      this.chatFormEl.addEventListener("submit", (event) => {
        event.preventDefault();
        this.handleSubmit();
      });

      if (this.sidebarToggleBtnEl && this.sidebarEl) {
        this.sidebarToggleBtnEl.addEventListener("click", () => {
          const isOpen = this.sidebarEl.classList.toggle("is-open");
          this.sidebarToggleBtnEl.setAttribute("aria-expanded", String(isOpen));
        });
      }
    },

    closeMobileSidebar() {
      if (this.sidebarEl && this.sidebarToggleBtnEl) {
        this.sidebarEl.classList.remove("is-open");
        this.sidebarToggleBtnEl.setAttribute("aria-expanded", "false");
      }
    },

    async selectAgent(agentId) {
      if (this.activeAgentId === agentId) return;
      this.activeAgentId = agentId;
      this.hideError();

      const nextUrl = new URL(window.location.href);
      nextUrl.searchParams.set("agent", agentId);
      window.history.replaceState({}, "", nextUrl.toString());

      const state = this.stateByAgent[agentId];
      if (state.activeConversationId && state.messages.length === 0 && !state.pending) {
        await this.loadConversationMessages(agentId, state.activeConversationId);
      } else {
        this.renderActiveAgent();
      }
    },

    async startNewConversation() {
      const agentId = this.activeAgentId;
      const state = this.stateByAgent[agentId];

      state.generation += 1;
      if (state.abortController) {
        state.abortController.abort();
        state.abortController = null;
      }
      state.pending = false;
      state.messages = [];
      this.hideError();

      try {
        const created = await AssistantClient.createConversation(agentId);
        state.activeConversationId = created.id;
        this.conversations = [created, ...this.conversations.filter((c) => c.id !== created.id)];
      } catch (err) {
        state.activeConversationId = null;
        this.showError(err.message || "No se pudo iniciar una nueva conversación.");
      }

      if (this.activeAgentId === agentId) {
        this.renderActiveAgent();
        this.messageInputEl.focus();
      }
    },

    async selectHistoryConversation(conv) {
      const agentId = conv.agente_id;
      const state = this.stateByAgent[agentId];

      if (state.pending) {
        this.showError("Espera a que finalice la consulta actual de este asistente antes de cambiar de conversación.");
        return;
      }

      this.hideError();
      this.activeAgentId = agentId;

      const nextUrl = new URL(window.location.href);
      nextUrl.searchParams.set("agent", agentId);
      window.history.replaceState({}, "", nextUrl.toString());

      await this.loadConversationMessages(agentId, conv.id);
      this.closeMobileSidebar();
    },

    async handleEndSession() {
      try {
        for (const agentId of ["agente1", "agente2"]) {
          const st = this.stateByAgent[agentId];
          st.generation += 1;
          if (st.abortController) {
            st.abortController.abort();
          }
          this.stateByAgent[agentId] = createEmptyAgentState();
        }
        await AssistantClient.endSession();
        this.conversations = [];
        this.hideError();
        this.renderActiveAgent();
        this.closeMobileSidebar();
      } catch (err) {
        this.showError(err.message || "No se pudo finalizar la sesión local.");
      }
    },

    renderActiveAgent() {
      const profile = AGENT_PROFILES[this.activeAgentId];
      const state = this.stateByAgent[this.activeAgentId];

      this.activeAgentNameEl.textContent = profile.name;
      this.activeAgentAreaEl.textContent = profile.area;

      document.querySelectorAll("[data-agent-id]").forEach((btn) => {
        const isCurrent = btn.getAttribute("data-agent-id") === this.activeAgentId;
        btn.classList.toggle("is-active", isCurrent);
        btn.setAttribute("aria-selected", String(isCurrent));
      });

      this.renderMessages();
      this.renderHistory();
      this.updateComposerState(state.pending);
    },

    renderHistory() {
      this.historyListEl.innerHTML = "";

      if (this.conversations.length === 0) {
        this.historyEmptyEl.hidden = false;
        return;
      }

      this.historyEmptyEl.hidden = true;
      const agentOrder = [this.activeAgentId, this.activeAgentId === "agente1" ? "agente2" : "agente1"];

      agentOrder.forEach((agentId) => {
        const groupConvs = this.conversations.filter((c) => c.agente_id === agentId);
        if (groupConvs.length === 0) return;

        const group = document.createElement("div");
        group.className = "history-group";

        const groupTitle = document.createElement("p");
        groupTitle.className = "history-group-title";
        groupTitle.textContent = AGENT_PROFILES[agentId].name;
        group.appendChild(groupTitle);

        const activeConvIdForAgent = this.stateByAgent[agentId].activeConversationId;

        groupConvs.forEach((conv) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "history-item-btn";
          if (conv.id === activeConvIdForAgent && agentId === this.activeAgentId) {
            btn.classList.add("is-active");
          }
          btn.title = conv.titulo;

          const titleSpan = document.createElement("span");
          titleSpan.className = "history-item-btn__title";
          titleSpan.textContent = conv.titulo || "Nueva conversación";

          const metaSpan = document.createElement("span");
          metaSpan.className = "history-item-btn__meta";
          const msgCount = Number(conv.total_mensajes || 0);
          metaSpan.textContent =
            msgCount > 0 ? msgCount + (msgCount === 1 ? " mensaje" : " mensajes") : "Sin mensajes";

          btn.appendChild(titleSpan);
          btn.appendChild(metaSpan);
          btn.addEventListener("click", () => {
            this.selectHistoryConversation(conv);
          });

          group.appendChild(btn);
        });

        this.historyListEl.appendChild(group);
      });
    },

    renderMessages() {
      const profile = AGENT_PROFILES[this.activeAgentId];
      const state = this.stateByAgent[this.activeAgentId];

      this.chatMessagesEl.innerHTML = "";

      const welcomeCard = document.createElement("section");
      welcomeCard.className = "chat-welcome";

      const title = document.createElement("h2");
      title.className = "chat-welcome__title";
      title.textContent = profile.welcomeTitle;

      const text = document.createElement("p");
      text.className = "chat-welcome__text";
      text.textContent = profile.welcomeText;

      welcomeCard.appendChild(title);
      welcomeCard.appendChild(text);

      const groupsWrap = document.createElement("div");
      groupsWrap.className = "suggested-groups";

      (profile.suggestionGroups || []).forEach((group) => {
        const groupEl = document.createElement("div");
        groupEl.className = "suggested-group";

        const groupHeader = document.createElement("div");
        groupHeader.className = "suggested-group__header";
        if (group.icon) {
          groupHeader.appendChild(createSvgIcon(group.icon));
        }

        const groupLabel = document.createElement("span");
        groupLabel.className = "suggested-label";
        groupLabel.textContent = group.title;
        groupHeader.appendChild(groupLabel);

        const sugList = document.createElement("div");
        sugList.className = "suggested-list";

        (group.items || []).forEach((question) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "suggested-btn";
          btn.textContent = question;
          btn.disabled = state.pending;
          btn.addEventListener("click", () => {
            this.submitMessageText(question);
          });
          sugList.appendChild(btn);
        });

        groupEl.appendChild(groupHeader);
        groupEl.appendChild(sugList);
        groupsWrap.appendChild(groupEl);
      });

      welcomeCard.appendChild(groupsWrap);

      if (Array.isArray(profile.capabilities) && profile.capabilities.length > 0) {
        const notesBar = document.createElement("div");
        notesBar.className = "welcome-notes";

        profile.capabilities.forEach((cap) => {
          const item = document.createElement("span");
          item.className = "welcome-note";
          if (cap.icon) {
            item.appendChild(createSvgIcon(cap.icon));
          }
          const spanText = document.createElement("span");
          spanText.textContent = cap.text;
          item.appendChild(spanText);
          notesBar.appendChild(item);
        });

        welcomeCard.appendChild(notesBar);
      }

      this.chatMessagesEl.appendChild(welcomeCard);

      state.messages.forEach((msg) => {
        const row = document.createElement("div");
        row.className =
          msg.role === "user" ? "message-row message-row--user" : "message-row message-row--assistant";

        const meta = document.createElement("div");
        meta.className = "message-meta";
        meta.textContent = msg.role === "user" ? "Tú" : profile.name;

        const bubble = document.createElement("div");
        bubble.className = "message-bubble";

        if (msg.role === "user") {
          bubble.textContent = msg.content;
          row.appendChild(meta);
          row.appendChild(bubble);
        } else {
          bubble.appendChild(MarkdownRenderer.render(msg.content));
          row.appendChild(meta);
          row.appendChild(bubble);

          const actions = document.createElement("div");
          actions.className = "message-actions";

          const copyBtn = document.createElement("button");
          copyBtn.type = "button";
          copyBtn.className = "copy-btn";
          copyBtn.textContent = "Copiar respuesta";
          copyBtn.addEventListener("click", () => {
            this.copyText(msg.content, copyBtn);
          });

          actions.appendChild(copyBtn);
          row.appendChild(actions);
        }

        this.chatMessagesEl.appendChild(row);
      });

      if (state.pending) {
        const loading = document.createElement("div");
        loading.className = "typing-indicator";
        loading.setAttribute("role", "status");

        const dots = document.createElement("span");
        dots.className = "typing-dots";
        dots.setAttribute("aria-hidden", "true");
        dots.appendChild(document.createElement("span"));
        dots.appendChild(document.createElement("span"));
        dots.appendChild(document.createElement("span"));

        const label = document.createElement("span");
        label.textContent = profile.name + " está procesando tu consulta...";

        loading.appendChild(dots);
        loading.appendChild(label);
        this.chatMessagesEl.appendChild(loading);
      }

      this.scrollToBottom();
    },

    async copyText(text, buttonEl) {
      try {
        await navigator.clipboard.writeText(text);
        const original = buttonEl.textContent;
        buttonEl.textContent = "Copiado";
        setTimeout(() => {
          buttonEl.textContent = original;
        }, 1800);
      } catch {
        this.showError("No se pudo copiar la respuesta al portapapeles.");
      }
    },

    updateCharCounter() {
      const len = this.messageInputEl.value.length;
      this.charCounterEl.textContent = len + " / " + MAX_MESSAGE_LENGTH;
      this.charCounterEl.classList.toggle("is-limit", len >= MAX_MESSAGE_LENGTH);
    },

    autoResizeTextarea() {
      this.messageInputEl.style.height = "auto";
      this.messageInputEl.style.height = Math.min(this.messageInputEl.scrollHeight, 180) + "px";
    },

    updateComposerState(isPending) {
      this.sendBtnEl.disabled = isPending;
      this.messageInputEl.disabled = isPending;
    },

    showError(message) {
      this.chatErrorTextEl.textContent = message;
      this.chatErrorEl.hidden = false;
    },

    hideError() {
      this.chatErrorEl.hidden = true;
      this.chatErrorTextEl.textContent = "";
    },

    scrollToBottom() {
      this.chatMessagesEl.scrollTop = this.chatMessagesEl.scrollHeight;
    },

    handleSubmit() {
      const rawValue = this.messageInputEl.value;
      this.submitMessageText(rawValue);
    },

    async submitMessageText(rawText) {
      const agentId = this.activeAgentId;
      const state = this.stateByAgent[agentId];

      if (state.pending) {
        return;
      }

      const trimmed = rawText.trim();
      if (!trimmed) {
        this.showError("Escribe una consulta antes de enviar.");
        this.messageInputEl.focus();
        return;
      }

      if (trimmed.length > MAX_MESSAGE_LENGTH) {
        this.showError("La consulta supera el límite de 4000 caracteres.");
        return;
      }

      this.hideError();

      const requestGeneration = state.generation;
      const abortController = new AbortController();
      state.abortController = abortController;
      state.pending = true;
      state.messages.push({ role: "user", content: trimmed });

      this.messageInputEl.value = "";
      this.updateCharCounter();
      this.autoResizeTextarea();

      if (this.activeAgentId === agentId) {
        this.renderMessages();
        this.updateComposerState(true);
      }

      try {
        const result = await AssistantClient.sendMessage(
          agentId,
          trimmed,
          state.activeConversationId,
          abortController.signal
        );

        if (state.generation !== requestGeneration) {
          return;
        }

        if (result.conversation) {
          state.activeConversationId = result.conversation.id;
          const updatedConv = Object.assign({}, result.conversation, {
            total_mensajes: state.messages.length + 1
          });
          this.conversations = [
            updatedConv,
            ...this.conversations.filter((c) => c.id !== updatedConv.id)
          ];
        }

        state.messages.push({ role: "assistant", content: result.reply });
      } catch (err) {
        if (err && err.name === "AbortError") {
          return;
        }
        if (state.generation !== requestGeneration) {
          return;
        }

        // Si falló el envío, retirar el mensaje optimista no persistido en SQLite
        state.messages.pop();

        const message =
          err && err.message
            ? err.message
            : "No se pudo conectar con el servicio de asistencia.";
        if (this.activeAgentId === agentId) {
          this.showError(message);
        }
      } finally {
        if (state.generation === requestGeneration) {
          state.pending = false;
          state.abortController = null;
          if (this.activeAgentId === agentId) {
            this.renderMessages();
            this.renderHistory();
            this.updateComposerState(false);
            this.messageInputEl.focus();
          }
        }
      }
    }
  };

  /* ========================================================================
     INICIALIZACIÓN
     ======================================================================== */
  document.addEventListener("DOMContentLoaded", () => {
    ThemeManager.init();
    NavigationController.init();
    ChatController.init();
  });
})();
