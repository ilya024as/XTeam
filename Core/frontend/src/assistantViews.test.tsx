// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { AssistantChatHead } from './assistantViews';

afterEach(cleanup);

describe('AssistantChatHead model state', () => {
  it('treats the backend AVAILABLE aggregate as live intelligence', () => {
    render(
      <AssistantChatHead activeMission={null} modelState="AVAILABLE" onNewMission={() => {}} />,
    );
    expect(screen.getByText('هوش زنده')).toBeTruthy();
    expect(screen.queryByText('هوش تأیید نشده')).toBeNull();
  });

  it('keeps legacy READY and VERIFIED states live', () => {
    for (const state of ['READY', 'VERIFIED']) {
      render(
        <AssistantChatHead activeMission={null} modelState={state} onNewMission={() => {}} />,
      );
      expect(screen.getByText('هوش زنده')).toBeTruthy();
      cleanup();
    }
  });

  it('shows the warning badge when no route is verified', () => {
    render(
      <AssistantChatHead activeMission={null} modelState="UNVERIFIED" onNewMission={() => {}} />,
    );
    expect(screen.getByText('هوش تأیید نشده')).toBeTruthy();
  });
});
