import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';

import { describeError } from '@/api/error-messages';
import { ApiError } from '@/api/errors';
import {
  Banner,
  Body,
  Button,
  Card,
  Heading,
  QueryState,
  Screen,
  TextField,
} from '@/components/ui';
import { useNetworkStatus } from '@/hooks/use-network-status';
import { formatDateTime } from '@/lib/company-time';
import { confirmAction } from '@/lib/confirm';

import { addJobNote, deleteJobNote, editJobNote } from '../api';
import { jobKeys, useJob, useJobNotes } from '../hooks';
import { MAX_NOTE_LENGTH, noteConflictSchema, type JobNote, type NoteConflict } from '../schemas';

export const OFFLINE_NOTES_MESSAGE = 'Changing notes needs an internet connection.';
export const NOTES_ACCESS_ENDED_MESSAGE = 'You no longer have access to this job’s notes.';

const count = (text: string) => text.length;

/** The character counter and the rule for a note's text: 1 to 2,000 characters after trimming. */
function NoteField({
  value,
  onChange,
  label,
  testID,
}: {
  value: string;
  onChange: (text: string) => void;
  label: string;
  testID: string;
}) {
  return (
    <>
      <TextField
        label={label}
        testID={testID}
        value={value}
        onChangeText={onChange}
        multiline
        maxLength={MAX_NOTE_LENGTH}
      />
      <Body muted testID={`${testID}-count`}>
        {count(value)} / {MAX_NOTE_LENGTH}
      </Body>
    </>
  );
}

const validText = (text: string) => text.trim().length > 0 && text.trim().length <= MAX_NOTE_LENGTH;

/** A job's notes (ADR 017). What each person may do comes only from the server's flags. */
export function JobNotesScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const jobId = Number(id);
  const queryClient = useQueryClient();
  const { isOnline } = useNetworkStatus();
  const offline = isOnline === false;
  const query = useJobNotes(jobId);
  const job = useJob(jobId).data?.data;
  const notes = query.data?.data.results ?? [];
  const canAdd = query.data?.data.can_add ?? false;

  const [draft, setDraft] = useState('');
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [conflict, setConflict] = useState<{
    noteId: number;
    mine: string;
    theirs: NoteConflict;
  } | null>(null);
  const [problem, setProblem] = useState<unknown>(null);

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: jobKeys.notes(jobId) }),
      queryClient.invalidateQueries({ queryKey: jobKeys.detail(jobId) }),
      queryClient.invalidateQueries({ queryKey: jobKeys.all }),
    ]);

  /** A refused write: show why and refresh, because the note or the person's access changed. */
  async function failed(error: unknown) {
    setProblem(error);
    if (
      error instanceof ApiError &&
      ['note_not_editable', 'note_deleted'].includes(error.code ?? '')
    ) {
      setEditing(null);
      await refresh();
    }
  }

  const add = useMutation({
    mutationFn: (text: string) => addJobNote(jobId, text.trim()),
    onMutate: () => setProblem(null),
    onSuccess: async () => {
      setDraft('');
      await refresh();
    },
    onError: failed,
  });

  const save = useMutation({
    mutationFn: ({ note, text, version }: { note: JobNote; text: string; version: number }) =>
      editJobNote(jobId, note.id, text.trim(), version),
    onMutate: () => setProblem(null),
    onSuccess: async () => {
      setEditing(null);
      setConflict(null);
      await refresh();
    },
    onError: async (error, { note, text }) => {
      if (error instanceof ApiError && error.code === 'note_edit_conflict') {
        const theirs = noteConflictSchema.safeParse(error.details);
        if (theirs.success) {
          setProblem(null);
          setConflict({ noteId: note.id, mine: text.trim(), theirs: theirs.data });
          return;
        }
      }
      await failed(error);
    },
  });

  const remove = useMutation({
    mutationFn: (note: JobNote) => deleteJobNote(jobId, note.id),
    onMutate: () => setProblem(null),
    onSuccess: refresh,
    onError: failed,
  });

  async function confirmDelete(note: JobNote) {
    if (
      await confirmAction(
        'Delete this note?',
        'It disappears from the list for everyone. This can’t be undone from the app.',
        'Delete',
      )
    ) {
      remove.mutate(note);
    }
  }

  const accessEnded = query.error instanceof ApiError && query.error.status === 404;
  const cached = query.data;

  return (
    <Screen refreshing={query.isRefetching} onRefresh={() => void query.refetch()}>
      <Stack.Screen options={{ title: job ? `Notes · ${job.job_number}` : 'Notes' }} />
      {cached?.fromCache ? (
        <Banner tone="info" testID="notes-offline-cache">
          Offline: showing notes from {formatDateTime(cached.fetchedAt)}.
        </Banner>
      ) : null}
      {offline ? (
        <Banner tone="warning" testID="notes-offline">
          {OFFLINE_NOTES_MESSAGE}
        </Banner>
      ) : null}
      {problem ? (
        <Banner tone="danger" testID="notes-error">
          {describeError(problem)}
        </Banner>
      ) : null}
      {accessEnded ? (
        <Banner tone="danger" testID="notes-access-ended">
          {NOTES_ACCESS_ENDED_MESSAGE}
        </Banner>
      ) : (
        <QueryState
          isLoading={query.isPending}
          error={query.error ? describeError(query.error) : null}
          empty={query.isSuccess && notes.length === 0}
          emptyText="No notes yet."
        />
      )}

      {canAdd ? (
        <Card testID="add-note">
          <Heading>Add note</Heading>
          <NoteField value={draft} onChange={setDraft} label="Note" testID="note-draft" />
          <Button
            label="Add note"
            testID="add-note-save"
            busy={add.isPending}
            disabled={offline || !validText(draft)}
            onPress={() => add.mutate(draft)}
          />
        </Card>
      ) : null}

      {notes.map((note) => {
        const isEditing = editing?.id === note.id;
        const inConflict = conflict?.noteId === note.id ? conflict : null;
        return (
          <Card key={note.id} testID={`note-${note.id}`}>
            <Body testID={`note-${note.id}-text`}>{note.text}</Body>
            <Body muted testID={`note-${note.id}-meta`}>
              {note.author?.name ?? 'Unknown'} · {formatDateTime(note.created_at)}
            </Body>
            {note.last_edited_at ? (
              <Body muted testID={`note-${note.id}-edited`}>
                Edited by {note.last_edited_by?.name ?? 'Unknown'} at{' '}
                {formatDateTime(note.last_edited_at)}
              </Body>
            ) : null}

            {inConflict ? (
              <Card testID={`conflict-${note.id}`}>
                <Banner tone="warning">Someone else changed this note</Banner>
                <Body muted>
                  {inConflict.theirs.edited_by?.name ?? 'Someone'}
                  {inConflict.theirs.edited_at
                    ? ` at ${formatDateTime(inConflict.theirs.edited_at)}`
                    : ''}
                  :
                </Body>
                <Body testID={`conflict-${note.id}-theirs`}>{inConflict.theirs.text}</Body>
                <Body muted>Your edit:</Body>
                <Body testID={`conflict-${note.id}-mine`}>{inConflict.mine}</Body>
                <Button
                  label="Re-apply my edit"
                  testID={`reapply-${note.id}`}
                  busy={save.isPending}
                  disabled={offline}
                  onPress={() =>
                    save.mutate({
                      note,
                      text: inConflict.mine,
                      version: inConflict.theirs.version,
                    })
                  }
                />
                <Button
                  label="Discard my edit"
                  variant="secondary"
                  testID={`discard-${note.id}`}
                  onPress={() => {
                    setConflict(null);
                    setEditing(null);
                    void refresh();
                  }}
                />
              </Card>
            ) : isEditing ? (
              <>
                <NoteField
                  value={editing.text}
                  onChange={(text) => setEditing({ id: note.id, text })}
                  label="Edit note"
                  testID={`edit-${note.id}-field`}
                />
                <Button
                  label="Save"
                  testID={`edit-${note.id}-save`}
                  busy={save.isPending}
                  disabled={offline || !validText(editing.text)}
                  onPress={() => save.mutate({ note, text: editing.text, version: note.version })}
                />
                <Button
                  label="Cancel"
                  variant="secondary"
                  testID={`edit-${note.id}-cancel`}
                  onPress={() => setEditing(null)}
                />
              </>
            ) : (
              <>
                {note.can_edit ? (
                  <Button
                    compact
                    label="Edit"
                    variant="secondary"
                    testID={`edit-${note.id}`}
                    disabled={offline}
                    onPress={() => setEditing({ id: note.id, text: note.text })}
                  />
                ) : null}
                {note.can_delete ? (
                  <Button
                    compact
                    label="Delete"
                    variant="danger"
                    testID={`delete-${note.id}`}
                    disabled={offline}
                    onPress={() => void confirmDelete(note)}
                  />
                ) : null}
              </>
            )}
          </Card>
        );
      })}
      {query.data && query.data.data.count > notes.length ? (
        <Body muted>
          Showing {notes.length} of {query.data.data.count} notes.
        </Body>
      ) : null}
    </Screen>
  );
}
