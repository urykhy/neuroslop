import { mount } from 'svelte';
import Connection from './Connection.svelte';
import './style.css';

const bridge = window.LibraryConnection;
if (bridge) {
  const params = new URLSearchParams(location.search);
  document.body.replaceChildren();
  mount(Connection, { target: document.body, props: {
    bridge, screen: params.get('screen'), server: params.get('server') || '',
  } });
}
