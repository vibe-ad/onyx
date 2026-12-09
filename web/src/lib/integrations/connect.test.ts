import {
  connectAction,
  connectWithOAuth,
  RedirectRefusedError,
} from "@/lib/integrations/connect";
import {
  makeAccess,
  makeMemberIntegration,
} from "@tests/setup/memberIntegrationTestUtils";

jest.mock("@opal/navigation", () => ({
  ...jest.requireActual("@opal/navigation"),
  loadPage: jest.fn(),
}));
jest.mock("@/lib/oauth/launch", () => ({
  ...jest.requireActual("@/lib/oauth/launch"),
  launchOAuth: jest.fn(),
}));

test("a member reconnects an own connection but not the organization one", () => {
  const needsReconnect = {
    state: "needs_reconnect" as const,
    reason: "Expired",
  };
  expect(
    connectAction(
      makeMemberIntegration({ auth_mode: "individual", status: needsReconnect })
    )
  ).toBe("reconnect");
  expect(
    connectAction(
      makeMemberIntegration({ auth_mode: "shared", status: needsReconnect })
    )
  ).toBeNull();
});

describe("connectWithOAuth", () => {
  const launch =
    jest.requireMock<typeof import("@/lib/oauth/launch")>("@/lib/oauth/launch");
  const navigation =
    jest.requireMock<typeof import("@opal/navigation")>("@opal/navigation");

  beforeEach(() => {
    (launch.launchOAuth as jest.Mock).mockRejectedValue(
      new launch.OAuthLaunchError("popup_blocked")
    );
    (navigation.loadPage as jest.Mock).mockClear();
  });

  test("a blocked tab moves the sign-in to this page", async () => {
    const start = jest.fn().mockResolvedValue("https://provider/auth");
    await expect(connectWithOAuth(start, "/back", () => true)).resolves.toBe(
      "redirected"
    );
    expect(navigation.loadPage).toHaveBeenCalledWith("https://provider/auth");
  });

  test("stays on the page when it could not keep its state", async () => {
    const start = jest.fn().mockResolvedValue("https://provider/auth");
    await expect(
      connectWithOAuth(start, "/back", () => false)
    ).rejects.toBeInstanceOf(RedirectRefusedError);
    expect(navigation.loadPage).not.toHaveBeenCalled();
  });
});
