/**
 * Job notes (ADR 017): the list, add, edit and delete, the flags that decide every button, the
 * edit conflict, a refused write, offline reading from the cache, and the character limit.
 * The API is mocked; what each person may do comes only from the server's flags.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react-native';
import { Alert } from 'react-native';

import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import { makeJob } from '@/test-utils/fixtures';
import { renderWithQuery as render } from '@/test-utils/render';

import { jobNotesSchema, type JobNote, type JobNotes } from '../schemas';
import {
  JobNotesScreen,
  NOTES_ACCESS_ENDED_MESSAGE,
  OFFLINE_NOTES_MESSAGE,
} from './job-notes-screen';

let mockOnline: boolean | undefined = true;
let mockNotes: JobNotes;
let mockCached = { fetchedAt: '2026-12-21T09:00:00-05:00', fromCache: false };
let mockListError: unknown = null;
const mockAdd = jest.fn();
const mockEdit = jest.fn();
const mockDelete = jest.fn();
const mockPush = jest.fn();
const mockRefetch = jest.fn();

jest.mock('@/hooks/use-network-status', () => ({
  useNetworkStatus: () => ({ isOnline: mockOnline }),
}));
jest.mock('expo-router', () => ({
  Stack: { Screen: () => null },
  useLocalSearchParams: () => ({ id: '1' }),
  useRouter: () => ({ push: mockPush, back: jest.fn() }),
}));
jest.mock('../api', () => ({
  addJobNote: (...a: unknown[]) => mockAdd(...a),
  editJobNote: (...a: unknown[]) => mockEdit(...a),
  deleteJobNote: (...a: unknown[]) => mockDelete(...a),
}));
jest.mock('../hooks', () => ({
  jobKeys: {
    all: ['jobs'],
    detail: (id: number) => ['jobs', 'detail', id],
    notes: (id: number) => ['jobs', 'notes', id],
  },
  useJob: () => ({ data: { data: mockJobForNotes } }),
  useJobNotes: () => ({
    data: mockListError ? undefined : { data: mockNotes, ...mockCached },
    error: mockListError,
    isPending: false,
    isSuccess: !mockListError,
    isRefetching: false,
    refetch: mockRefetch,
  }),
}));

let mockJobForNotes = makeJob({ id: 1 });

const note = (id: number, over: Partial<JobNote> = {}): JobNote => ({
  id,
  text: `Note ${id}`,
  author: { id: 3, name: 'Wendy Worker' },
  created_at: '2026-12-21T09:00:00-05:00',
  last_edited_by: null,
  last_edited_at: null,
  version: 1,
  can_edit: true,
  can_delete: true,
  ...over,
});
const page = (notes: JobNote[], can_add = true): JobNotes => ({
  count: notes.length,
  can_add,
  results: notes,
});

let alertSpy: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  mockOnline = true;
  mockListError = null;
  mockCached = { fetchedAt: '2026-12-21T09:00:00-05:00', fromCache: false };
  mockNotes = page([note(2), note(1)]);
  mockAdd.mockResolvedValue(note(9));
  mockEdit.mockResolvedValue(note(1));
  mockDelete.mockResolvedValue(undefined);
  alertSpy = jest
    .spyOn(Alert, 'alert')
    .mockImplementation((_t, _m, buttons) => buttons?.at(-1)?.onPress?.());
});
afterEach(() => alertSpy.mockRestore());

describe('the list', () => {
  it('shows each note with its author and time, in the server’s newest-first order', async () => {
    await render(<JobNotesScreen />);
    const order = screen.getAllByTestId(/^note-\d+$/).map((n) => n.props.testID);
    expect(order).toEqual(['note-2', 'note-1']);
    expect(screen.getByTestId('note-2-text')).toHaveTextContent('Note 2');
    expect(screen.getByTestId('note-2-meta')).toHaveTextContent(/Wendy Worker · /);
    expect(screen.queryByTestId('note-2-edited')).toBeNull();
  });

  it('keeps line breaks and shows "Edited by … at …" for an edited note', async () => {
    mockNotes = page([
      note(1, {
        text: 'Line one\nLine two',
        last_edited_by: { id: 4, name: 'Lee Lead' },
        last_edited_at: '2026-12-21T09:30:00-05:00',
        version: 2,
      }),
    ]);
    await render(<JobNotesScreen />);
    expect(screen.getByTestId('note-1-text').props.children).toBe('Line one\nLine two');
    expect(screen.getByTestId('note-1-edited')).toHaveTextContent(/Edited by Lee Lead at /);
  });

  it('says so when there are no notes', async () => {
    mockNotes = page([]);
    await render(<JobNotesScreen />);
    expect(screen.getByText('No notes yet.')).toBeTruthy();
  });
});

describe('the flags decide every button', () => {
  it('shows Add, Edit and Delete to someone who may do all three', async () => {
    await render(<JobNotesScreen />);
    expect(screen.getByTestId('add-note')).toBeTruthy();
    expect(screen.getByTestId('edit-1')).toBeTruthy();
    expect(screen.getByTestId('delete-1')).toBeTruthy();
  });

  it('shows a Manager who is not assigned Delete only', async () => {
    mockNotes = page([note(1, { can_edit: false, can_delete: true })], false);
    await render(<JobNotesScreen />);
    expect(screen.queryByTestId('add-note')).toBeNull();
    expect(screen.queryByTestId('edit-1')).toBeNull();
    expect(screen.getByTestId('delete-1')).toBeTruthy();
  });

  it('shows a reader nothing to press', async () => {
    mockNotes = page([note(1, { can_edit: false, can_delete: false })], false);
    await render(<JobNotesScreen />);
    expect(screen.queryByTestId('add-note')).toBeNull();
    expect(screen.queryByTestId('edit-1')).toBeNull();
    expect(screen.queryByTestId('delete-1')).toBeNull();
    expect(screen.getByTestId('note-1-text')).toBeTruthy();
  });
});

describe('add, edit and delete', () => {
  it('adds a note (trimmed) and clears the field', async () => {
    await render(<JobNotesScreen />);
    await fireEvent.changeText(screen.getByTestId('note-draft'), '  Gate code 4411\nCall Lee  ');
    await fireEvent.press(screen.getByTestId('add-note-save'));
    await waitFor(() => expect(mockAdd).toHaveBeenCalledWith(1, 'Gate code 4411\nCall Lee'));
    await waitFor(() => expect(screen.getByTestId('note-draft').props.value).toBe(''));
  });

  it('will not add an empty or whitespace-only note', async () => {
    await render(<JobNotesScreen />);
    expect(screen.getByTestId('add-note-save')).toBeDisabled();
    await fireEvent.changeText(screen.getByTestId('note-draft'), '   \n ');
    expect(screen.getByTestId('add-note-save')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('add-note-save'));
    expect(mockAdd).not.toHaveBeenCalled();
  });

  it('edits a note from the version it showed', async () => {
    mockNotes = page([note(1, { version: 3 })]);
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('edit-1'));
    expect(screen.getByTestId('edit-1-field').props.value).toBe('Note 1');
    await fireEvent.changeText(screen.getByTestId('edit-1-field'), 'Changed text');
    await fireEvent.press(screen.getByTestId('edit-1-save'));
    await waitFor(() => expect(mockEdit).toHaveBeenCalledWith(1, 1, 'Changed text', 3));
    await waitFor(() => expect(screen.queryByTestId('edit-1-field')).toBeNull());
  });

  it('cancels an edit without calling the server', async () => {
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('edit-1'));
    await fireEvent.press(screen.getByTestId('edit-1-cancel'));
    expect(mockEdit).not.toHaveBeenCalled();
    expect(screen.getByTestId('edit-1')).toBeTruthy();
  });

  it('deletes only after a confirmation', async () => {
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('delete-2'));
    expect(alertSpy.mock.calls[0]![0]).toBe('Delete this note?');
    await waitFor(() => expect(mockDelete).toHaveBeenCalledWith(1, 2));
  });

  it('does not delete when the confirmation is cancelled', async () => {
    alertSpy.mockImplementation((_t, _m, buttons) => buttons?.[0]?.onPress?.());
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('delete-2'));
    expect(mockDelete).not.toHaveBeenCalled();
  });
});

describe('the character limit', () => {
  it('counts up to 2,000 and stops typing there', async () => {
    await render(<JobNotesScreen />);
    expect(screen.getByTestId('note-draft-count')).toHaveTextContent('0 / 2000');
    expect(screen.getByTestId('note-draft').props.maxLength).toBe(2000);
    await fireEvent.changeText(screen.getByTestId('note-draft'), 'a'.repeat(2000));
    expect(screen.getByTestId('note-draft-count')).toHaveTextContent('2000 / 2000');
    expect(screen.getByTestId('add-note-save')).toBeEnabled();
  });

  it('refuses a pasted 2,001 characters', async () => {
    await render(<JobNotesScreen />);
    await fireEvent.changeText(screen.getByTestId('note-draft'), 'a'.repeat(2001));
    expect(screen.getByTestId('add-note-save')).toBeDisabled();
  });
});

describe('an edit conflict', () => {
  const conflict = new ApiError(409, 'note_edit_conflict', 'Someone else changed this note.', {
    text: 'Lee’s version',
    version: 4,
    edited_by: { id: 4, name: 'Lee Lead' },
    edited_at: '2026-12-21T09:40:00-05:00',
  });

  async function startConflict() {
    mockEdit.mockRejectedValueOnce(conflict);
    mockNotes = page([note(1, { version: 3 })]);
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('edit-1'));
    await fireEvent.changeText(screen.getByTestId('edit-1-field'), 'My version');
    await fireEvent.press(screen.getByTestId('edit-1-save'));
    await screen.findByTestId('conflict-1');
  }

  it('shows their text and mine, with what to do', async () => {
    await startConflict();
    expect(screen.getByText('Someone else changed this note')).toBeTruthy();
    expect(screen.getByTestId('conflict-1-theirs')).toHaveTextContent('Lee’s version');
    expect(screen.getByTestId('conflict-1-mine')).toHaveTextContent('My version');
    expect(screen.getByTestId('note-1-text')).toBeTruthy();
  });

  it('re-applies my edit on the latest version', async () => {
    await startConflict();
    await fireEvent.press(screen.getByTestId('reapply-1'));
    await waitFor(() => expect(mockEdit).toHaveBeenLastCalledWith(1, 1, 'My version', 4));
    await waitFor(() => expect(screen.queryByTestId('conflict-1')).toBeNull());
  });

  it('discards my edit and refreshes', async () => {
    await startConflict();
    await fireEvent.press(screen.getByTestId('discard-1'));
    expect(screen.queryByTestId('conflict-1')).toBeNull();
    expect(mockEdit).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('edit-1')).toBeTruthy();
  });

  it('can conflict again: re-applying onto an even newer version shows the new one', async () => {
    await startConflict();
    mockEdit.mockRejectedValueOnce(
      new ApiError(409, 'note_edit_conflict', 'x', { text: 'Newest', version: 5 }),
    );
    await fireEvent.press(screen.getByTestId('reapply-1'));
    await waitFor(() =>
      expect(screen.getByTestId('conflict-1-theirs')).toHaveTextContent('Newest'),
    );
  });
});

describe('a refused write', () => {
  it('shows the message for note_not_editable and refreshes (access may have ended)', async () => {
    mockEdit.mockRejectedValue(new ApiError(403, 'note_not_editable', 'raw'));
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('edit-1'));
    await fireEvent.changeText(screen.getByTestId('edit-1-field'), 'x');
    await fireEvent.press(screen.getByTestId('edit-1-save'));
    expect(await screen.findByTestId('notes-error')).toHaveTextContent(/can’t change this note/);
    await waitFor(() => expect(screen.queryByTestId('edit-1-field')).toBeNull());
  });

  it('tells you when the note was deleted meanwhile', async () => {
    mockDelete.mockRejectedValue(new ApiError(409, 'note_deleted', 'raw'));
    await render(<JobNotesScreen />);
    await fireEvent.press(screen.getByTestId('delete-1'));
    expect(await screen.findByTestId('notes-error')).toHaveTextContent('This note was deleted.');
  });

  it('shows validation messages from the server', async () => {
    mockAdd.mockRejectedValue(
      new ApiError(400, 'validation_error', 'Invalid input.', {
        text: ['A note cannot be empty.'],
      }),
    );
    await render(<JobNotesScreen />);
    await fireEvent.changeText(screen.getByTestId('note-draft'), 'ok');
    await fireEvent.press(screen.getByTestId('add-note-save'));
    expect(await screen.findByTestId('notes-error')).toHaveTextContent(
      'text: A note cannot be empty.',
    );
  });

  it('says access ended when the list itself is 404', async () => {
    mockListError = new ApiError(404, 'not_found', 'Not found.');
    await render(<JobNotesScreen />);
    expect(screen.getByTestId('notes-access-ended')).toHaveTextContent(NOTES_ACCESS_ENDED_MESSAGE);
    expect(screen.queryByTestId('add-note')).toBeNull();
  });

  it('has a plain message for every notes error code', () => {
    for (const [code, expected] of [
      ['note_not_editable', /can’t change this note/],
      ['note_edit_conflict', /Someone else changed this note/],
      ['note_deleted', /This note was deleted/],
    ] as const) {
      expect(describeError(new ApiError(400, code, 'raw'))).toMatch(expected);
    }
  });
});

describe('offline', () => {
  it('reads the cached list with its time, and disables every write with the message', async () => {
    mockOnline = false;
    mockCached = { fetchedAt: '2026-12-21T09:00:00-05:00', fromCache: true };
    await render(<JobNotesScreen />);

    expect(screen.getByTestId('notes-offline-cache')).toHaveTextContent(
      /^Offline: showing notes from .*\.$/,
    );
    expect(screen.getByTestId('notes-offline')).toHaveTextContent(OFFLINE_NOTES_MESSAGE);
    expect(screen.getByTestId('note-1-text')).toHaveTextContent('Note 1');
    expect(screen.getByTestId('edit-1')).toBeDisabled();
    expect(screen.getByTestId('delete-1')).toBeDisabled();
    await fireEvent.changeText(screen.getByTestId('note-draft'), 'typed offline');
    expect(screen.getByTestId('add-note-save')).toBeDisabled();
    await fireEvent.press(screen.getByTestId('add-note-save'));
    expect(mockAdd).not.toHaveBeenCalled();
  });
});

describe('the schema', () => {
  it('parses the notes page and defaults the edit fields', () => {
    const parsed = jobNotesSchema.parse({
      count: 1,
      can_add: false,
      results: [
        {
          id: 1,
          text: 'x',
          author: { id: 1, name: 'A' },
          created_at: '2026-12-21T09:00:00-05:00',
          version: 1,
          can_edit: false,
          can_delete: true,
        },
      ],
    });
    expect(parsed.results[0]!.last_edited_at).toBeNull();
  });
});
