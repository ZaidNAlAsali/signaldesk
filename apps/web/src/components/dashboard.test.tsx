import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Dashboard } from "./dashboard";

const CASE = {
  id: "case-ar-1",
  reference: "OPS-2026-ABC123",
  title: "طلب صلاحية مؤقتة",
  description: "نحتاج صلاحية دخول مؤقتة إلى حساب التقارير لمدة أسبوع.",
  requester: "فريق العمليات",
  language: "ar",
  category: null,
  priority: null,
  status: "new",
  created_at: "2026-07-10T12:00:00Z",
  updated_at: "2026-07-10T12:00:00Z",
  latest_analysis: null,
};

const EMPTY_ANALYTICS = {
  total: 0,
  by_status: {},
  by_priority: {},
  by_category: {},
  high_risk_open: 0,
  average_confidence: 0,
};

const ARABIC_ANALYSIS = {
  id: "analysis-ar-1",
  case_id: CASE.id,
  provider: "demo-rules",
  summary: "يحتاج الطلب إلى مراجعة صلاحية الوصول المؤقتة.",
  category: "access",
  priority: "medium",
  risk_score: 52,
  confidence: 0.82,
  rationale: "تطابق الطلب مع ضوابط الوصول والحد الأدنى من الصلاحيات.",
  recommended_action: "تحقق من موافقة المدير وحدد تاريخ انتهاء الصلاحية.",
  policy_evidence: [
    {
      source_id: "access__ar__least-privilege",
      source_title: "سياسة الصلاحيات والحد الأدنى من الوصول",
      source_language: "ar",
      source_content_sha256: "a".repeat(64),
      excerpt: "يجب منح المستخدم أقل مستوى من الصلاحيات ولأقصر مدة لازمة.",
      retrieval_score: 5.2,
    },
  ],
  redactions: [],
  created_at: "2026-07-10T12:01:00Z",
};

const ARABIC_ANALYZED_CASE = {
  ...CASE,
  category: "access",
  priority: "medium",
  status: "analyzed",
  latest_analysis: ARABIC_ANALYSIS,
  updated_at: "2026-07-10T12:01:00Z",
};

class FakeWebSocket {
  static OPEN = 1;
  readyState = FakeWebSocket.OPEN;
  onopen: (() => void) | null = null;
  onmessage: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: (() => void) | null = null;

  constructor() {
    window.setTimeout(() => this.onopen?.(), 0);
  }

  send() {}
  close() {}
}

function jsonResponse(value: unknown) {
  return Promise.resolve(
    new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } }),
  );
}

beforeEach(() => {
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith("/api/cases")) return jsonResponse([CASE]);
      if (url.endsWith("/api/analytics")) {
        return jsonResponse({
          total: 1,
          by_status: { new: 1 },
          by_priority: { untriaged: 1 },
          by_category: { untriaged: 1 },
          high_risk_open: 0,
          average_confidence: 0,
        });
      }
      if (url.endsWith("/audit/verify")) {
        return jsonResponse({ valid: true, event_count: 1, first_invalid_event_id: null });
      }
      if (url.endsWith("/audit")) {
        return jsonResponse([
          {
            id: "audit-1",
            case_id: CASE.id,
            sequence: 1,
            event_type: "case.created",
            actor: CASE.requester,
            payload: {},
            previous_hash: "",
            event_hash: "abc123",
            created_at: CASE.created_at,
          },
        ]);
      }
      throw new Error(`Unhandled test request: ${url}`);
    }),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Dashboard", () => {
  it("renders Arabic case content RTL and verifies the audit chain", async () => {
    render(<Dashboard />);

    expect(screen.getByRole("heading", { name: "Context before conclusions." })).toBeInTheDocument();
    const heading = await screen.findByRole("heading", { name: CASE.title });
    expect(heading).toHaveAttribute("dir", "rtl");
    await waitFor(() => expect(screen.getByText("1 events verified")).toBeInTheDocument());
    expect(screen.getByText("#1 · Case Created")).toBeInTheDocument();
  });

  it("renders Arabic generated output, requester text, and policy evidence RTL", async () => {
    vi.mocked(fetch).mockImplementation((input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith("/api/cases")) return jsonResponse([ARABIC_ANALYZED_CASE]);
      if (url.endsWith("/api/analytics")) {
        return jsonResponse({
          total: 1,
          by_status: { analyzed: 1 },
          by_priority: { medium: 1 },
          by_category: { access: 1 },
          high_risk_open: 0,
          average_confidence: 0.82,
        });
      }
      if (url.endsWith("/audit/verify")) {
        return jsonResponse({ valid: true, event_count: 2, first_invalid_event_id: null });
      }
      if (url.endsWith("/audit")) return jsonResponse([]);
      throw new Error(`Unhandled test request: ${url}`);
    });

    render(<Dashboard />);

    const generated = [
      ARABIC_ANALYSIS.summary,
      ARABIC_ANALYSIS.rationale,
      ARABIC_ANALYSIS.recommended_action,
      ARABIC_ANALYSIS.policy_evidence[0].excerpt,
    ];
    for (const text of generated) {
      const element = await screen.findByText(text);
      expect(element).toHaveAttribute("dir", "rtl");
      expect(element).toHaveAttribute("lang", "ar");
    }
    for (const requester of screen.getAllByText(CASE.requester)) {
      expect(requester).toHaveAttribute("dir", "rtl");
      expect(requester).toHaveAttribute("lang", "ar");
    }
    expect(screen.getByText(ARABIC_ANALYSIS.policy_evidence[0].source_id)).toBeInTheDocument();
    expect(screen.getByText(ARABIC_ANALYSIS.policy_evidence[0].source_content_sha256)).toBeInTheDocument();
    expect(screen.getByLabelText("Retrieval score 5.2")).toBeInTheDocument();
  });

  it("switches intake fields to RTL when Arabic is selected", async () => {
    render(<Dashboard />);
    await screen.findByRole("heading", { name: CASE.title });

    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    expect(screen.getByLabelText("Title")).toHaveFocus();
    fireEvent.change(screen.getByLabelText("Language"), { target: { value: "ar" } });

    expect(screen.getByLabelText("Title")).toHaveAttribute("dir", "rtl");
    expect(screen.getByLabelText("Description")).toHaveAttribute("dir", "rtl");
    expect(screen.getByLabelText("Requester")).toHaveAttribute("dir", "rtl");

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Create a request" })).not.toBeInTheDocument();
  });

  it("makes queue search and review filters explicit", async () => {
    render(<Dashboard />);
    await screen.findByRole("heading", { name: CASE.title });

    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.change(screen.getByRole("textbox", { name: "Search requests" }), { target: { value: "missing request" } });
    expect(screen.getByText("No matching requests")).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: "Search requests" }), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(screen.getByRole("button", { name: "Open" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: new RegExp(CASE.reference) })).toHaveAttribute("aria-current", "true");
  });

  it("synchronizes override controls after create and analyze before immediate override", async () => {
    const createdCase = {
      ...CASE,
      id: "case-created-1",
      reference: "OPS-2026-CREATED",
      title: "Portal outage after release",
      description: "The customer portal is down and all external users are blocked.",
      requester: "Operations",
      language: "en",
    };
    const analysis = {
      ...ARABIC_ANALYSIS,
      id: "analysis-created-1",
      case_id: createdCase.id,
      summary: "The portal outage blocks all external users.",
      category: "incident",
      priority: "high",
      risk_score: 74,
      rationale: "The request describes a complete customer-facing service outage.",
      recommended_action: "Assign an incident owner and confirm the impact immediately.",
      policy_evidence: [],
    };
    let storedCases: unknown[] = [];
    let decisionBody: Record<string, unknown> | null = null;

    vi.mocked(fetch).mockImplementation((input: string | URL | Request, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/cases") && method === "GET") return jsonResponse(storedCases);
      if (url.endsWith("/api/cases") && method === "POST") {
        storedCases = [createdCase];
        return jsonResponse(createdCase);
      }
      if (url.endsWith(`/api/cases/${createdCase.id}/analyze`)) {
        storedCases = [{
          ...createdCase,
          category: "incident",
          priority: "high",
          status: "analyzed",
          latest_analysis: analysis,
        }];
        return jsonResponse(analysis);
      }
      if (url.endsWith(`/api/cases/${createdCase.id}/decision`)) {
        decisionBody = JSON.parse(String(init?.body));
        storedCases = [{
          ...createdCase,
          category: "incident",
          priority: "critical",
          status: "overridden",
          latest_analysis: analysis,
        }];
        return jsonResponse({ id: "decision-1" });
      }
      if (url.endsWith("/api/analytics")) {
        return jsonResponse({ ...EMPTY_ANALYTICS, total: storedCases.length });
      }
      if (url.endsWith("/audit/verify")) {
        return jsonResponse({ valid: true, event_count: 1, first_invalid_event_id: null });
      }
      if (url.endsWith("/audit")) return jsonResponse([]);
      throw new Error(`Unhandled test request: ${method} ${url}`);
    });

    render(<Dashboard />);
    await screen.findByRole("heading", { name: "Context before conclusions." });
    fireEvent.click(screen.getByRole("button", { name: "New request" }));
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: createdCase.title } });
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: createdCase.description } });
    fireEvent.change(screen.getByLabelText("Requester"), { target: { value: createdCase.requester } });
    fireEvent.click(screen.getByRole("button", { name: "Create request" }));

    await screen.findByRole("heading", { name: createdCase.title });
    fireEvent.click(screen.getByRole("button", { name: "Analyze request" }));

    expect(await screen.findByText(analysis.summary)).toBeInTheDocument();
    const category = screen.getByRole("combobox", { name: "Override category" });
    const priority = screen.getByRole("combobox", { name: "Override priority" });
    await waitFor(() => {
      expect(category).toHaveValue("incident");
      expect(priority).toHaveValue("high");
    });
    expect(screen.getByRole("button", { name: "Apply override" })).toBeDisabled();

    fireEvent.change(screen.getByLabelText("Decision note"), {
      target: { value: "Confirmed complete public impact." },
    });
    fireEvent.change(priority, { target: { value: "critical" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply override" }));

    await waitFor(() => expect(decisionBody).toEqual({
      action: "override",
      actor: "Demo reviewer",
      note: "Confirmed complete public impact.",
      category: "incident",
      priority: "critical",
    }));
  });

  it("requires a meaningful note and an actual override change in reviewer controls", async () => {
    vi.mocked(fetch).mockImplementation((input: string | URL | Request) => {
      const url = String(input);
      if (url.endsWith("/api/cases")) return jsonResponse([ARABIC_ANALYZED_CASE]);
      if (url.endsWith("/api/analytics")) return jsonResponse(EMPTY_ANALYTICS);
      if (url.endsWith("/audit/verify")) {
        return jsonResponse({ valid: true, event_count: 2, first_invalid_event_id: null });
      }
      if (url.endsWith("/audit")) return jsonResponse([]);
      throw new Error(`Unhandled test request: ${url}`);
    });

    render(<Dashboard />);
    await screen.findByText(ARABIC_ANALYSIS.summary);

    const approve = screen.getByRole("button", { name: "Approve" });
    const reject = screen.getByRole("button", { name: "Reject" });
    const override = screen.getByRole("button", { name: "Apply override" });
    expect(approve).toBeDisabled();
    expect(reject).toBeDisabled();
    expect(override).toBeDisabled();

    const note = screen.getByLabelText("Decision note");
    expect(note).toHaveAttribute("required");
    expect(note).toHaveAttribute("minlength", "8");
    fireEvent.change(note, { target: { value: "short" } });
    expect(approve).toBeDisabled();
    fireEvent.change(note, { target: { value: "Verified access scope." } });
    expect(approve).toBeEnabled();
    expect(reject).toBeEnabled();
    expect(override).toBeDisabled();

    fireEvent.change(screen.getByRole("combobox", { name: "Override priority" }), {
      target: { value: "high" },
    });
    expect(override).toBeEnabled();
  });
});
