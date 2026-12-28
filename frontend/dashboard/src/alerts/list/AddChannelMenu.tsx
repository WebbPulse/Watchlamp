import { Button, Menu, MenuItem } from '@webbpulse/ui';
import { useNavigate } from 'react-router-dom';

import { FORM_TYPES } from '../channel/forms';
import { CHANNEL_LABELS, newChannelPath } from '../channels';

/**
 * The button that opens a menu of the kinds of channel to add.
 *
 * @returns The menu and its button.
 */
export function AddChannelMenu() {
  const navigate = useNavigate();
  return (
    <Menu
      trigger={<Button>Add channel</Button>}
      label="Kind of channel"
      align="end"
    >
      {FORM_TYPES.map((type) => (
        <MenuItem
          key={type}
          onSelect={() => {
            void navigate(newChannelPath(type));
          }}
        >
          {CHANNEL_LABELS[type]}
        </MenuItem>
      ))}
    </Menu>
  );
}
