import { useState } from 'react';

import { Banner, Body, Button, Card, Heading } from '@/components/ui';
import { formatDateTime } from '@/lib/company-time';
import { shareText } from '@/lib/share';

import type { IssuedInvite } from '../schemas';

export const SHARE_SHEET_TEXT = (name: string, url: string) =>
  `Hello ${name}, use this link to set your EL WorkForce password: ${url}`;

/**
 * The outcome of an invite, resend or reset. The link is single use and shown only now (the
 * server never gives it again). With `email_sent` false, sharing it is the main action.
 */
export function InviteResult({
  issued,
  kind = 'invite',
  onDone,
}: {
  issued: IssuedInvite;
  /** An invitation (add or resend) or a password reset: only the sent message differs. */
  kind?: 'invite' | 'reset';
  onDone?: () => void;
}) {
  const [failed, setFailed] = useState(false);

  async function share() {
    setFailed(false);
    try {
      await shareText(
        SHARE_SHEET_TEXT(issued.name || issued.email, issued.invite_url),
        'EL WorkForce invite link',
      );
    } catch {
      setFailed(true);
    }
  }

  return (
    <Card testID="invite-result">
      {issued.email_sent ? (
        <Banner tone="success" testID="invite-sent">
          {kind === 'reset' ? 'Password reset link sent to' : 'Invite sent to'} {issued.email}
        </Banner>
      ) : (
        <Banner tone="warning" testID="invite-not-sent">
          The email could not be sent. Share the link instead.
        </Banner>
      )}
      <Heading>{issued.name || issued.email}</Heading>
      <Body muted testID="invite-link-note">
        This link can be used once. It expires on {formatDateTime(issued.expires_at)}. Only send it
        to {issued.name || issued.email}.
      </Body>
      {failed ? <Banner tone="danger">The share sheet could not be opened.</Banner> : null}
      <Button
        label="Share invite link"
        variant={issued.email_sent ? 'secondary' : 'primary'}
        testID="share-invite-link"
        onPress={() => void share()}
      />
      {onDone ? (
        <Button label="Done" variant="secondary" testID="invite-done" onPress={onDone} />
      ) : null}
    </Card>
  );
}
