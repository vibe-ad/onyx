import { useState } from "react";
import { render, screen, setupUser, waitFor } from "@tests/setup/test-utils";
import SkillContentsTab from "@/sections/customize/SkillContentsTab";
import type { SkillEditableDetail } from "@/lib/skills/types";

const mockFetch = jest.fn();
jest.mock("@/lib/fetcher", () => ({
  ...jest.requireActual("@/lib/fetcher"),
  errorHandlingFetcher: (...args: unknown[]) => mockFetch(...args),
}));

const mockPatchUserSkill = jest.fn();
const mockRemoveUserSkillFile = jest.fn();
jest.mock("@/lib/skills/api", () => ({
  ...jest.requireActual("@/lib/skills/api"),
  patchPlugin: (...args: unknown[]) => mockPatchUserSkill(...args),
  removePluginFile: (...args: unknown[]) => mockRemoveUserSkillFile(...args),
}));

const detail = {
  id: "skill-id",
  name: "report-writer",
  description: "Writes reports",
  instructions_markdown: "Write the report.",
  current_version_id: "v1",
  files: [{ path: "notes.md", size: 4 }],
} as SkillEditableDetail;

function Harness({
  onSaved = async () => true,
  canEdit = true,
}: {
  onSaved?: () => Promise<boolean>;
  canEdit?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <SkillContentsTab
      name={detail.name}
      description={detail.description}
      versionNumber={1}
      instructions={detail.instructions_markdown}
      files={detail.files}
      detail={canEdit ? detail : undefined}
      editing={editing}
      onEditingChange={setEditing}
      onDirtyChange={() => {}}
      confirmLeave={(leave) => leave()}
      onSaved={onSaved}
    />
  );
}

describe("SkillContentsTab file view", () => {
  beforeEach(() => {
    mockFetch.mockReset().mockImplementation(async (url: string) => {
      if (url === "/api/plugins/skill-id/versions/v1/file?path=notes.md")
        return { text: "# Notes\n\nRead the **notes**.", published_text: null };
      throw new Error(`Unexpected fetch ${url}`);
    });
  });

  it("shows a saved markdown file rendered, or as its source", async () => {
    const user = setupUser();
    render(<Harness />);
    await user.click(screen.getByRole("button", { name: "notes.md" }));

    expect(await screen.findByText("Notes")).toBeInTheDocument();
    expect(screen.queryByText("# Notes")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Raw markdown" }));
    expect(await screen.findByText("# Notes")).toBeInTheDocument();
  });

  it("shows no file text to a user who may not edit the skill", async () => {
    const user = setupUser();
    render(<Harness canEdit={false} />);
    await user.click(screen.getByRole("button", { name: "notes.md" }));

    expect(
      screen.getByText(
        "Onyx shows the text of SKILL.md only. This file is part of the skill."
      )
    ).toBeInTheDocument();
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

describe("SkillContentsTab partial save", () => {
  beforeEach(() => {
    mockFetch.mockReset().mockResolvedValue({
      text: "notes",
      published_text: null,
    });
    mockPatchUserSkill.mockReset();
    mockRemoveUserSkillFile.mockReset();
  });

  it("reloads the saved version after a later step fails, and retries only the rest from it", async () => {
    const user = setupUser();
    const onSaved = jest.fn().mockResolvedValue(true);
    mockPatchUserSkill.mockResolvedValue({ current_version_id: "v2" });
    mockRemoveUserSkillFile
      .mockRejectedValueOnce(new Error("Remove failed"))
      .mockResolvedValueOnce({ current_version_id: "v3" });

    render(<Harness onSaved={onSaved} />);
    await user.click(screen.getByRole("button", { name: "Edit" }));
    const editor = screen.getByRole("textbox", { name: "SKILL.md" });
    await user.clear(editor);
    await user.click(editor);
    await user.paste(
      '---\nname: "report-writer"\ndescription: "Writes better reports"\n---\n\nWrite the report.'
    );
    await user.click(screen.getByRole("button", { name: "notes.md" }));
    await user.click(screen.getByRole("button", { name: "Remove notes.md" }));
    await user.click(screen.getByRole("button", { name: "Save Version" }));

    await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
    expect(mockRemoveUserSkillFile).toHaveBeenCalledWith(
      "skill-id",
      "notes.md",
      "v2"
    );

    await user.click(screen.getByRole("button", { name: "Save Version" }));
    await waitFor(() =>
      expect(mockRemoveUserSkillFile).toHaveBeenCalledTimes(2)
    );
    expect(mockPatchUserSkill).toHaveBeenCalledTimes(1);
    expect(mockRemoveUserSkillFile).toHaveBeenLastCalledWith(
      "skill-id",
      "notes.md",
      "v2"
    );
  });
});
