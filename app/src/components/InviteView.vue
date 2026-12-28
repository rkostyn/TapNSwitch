<script setup lang="ts">
  // The screen an Invite link opens: create a User, then go and log in.
  import { ref } from 'vue'
  import { apiErrorMessage, errorStatus, failureForLog, register } from '../api'

  const props = defineProps<{ invite: string }>()

  // This page without its hash: the scoring app, with Log In
  const appUrl = location.pathname

  const username = ref('')
  const email = ref('')
  const password = ref('')
  const error = ref('')
  const loading = ref(false)
  const createdUsername = ref('')

  async function submit() {
    if (loading.value) return
    error.value = ''
    loading.value = true
    try {
      const user = await register({
        username: username.value,
        email: email.value,
        password: password.value,
        invite: props.invite,
      })
      createdUsername.value = user.username
    } catch (e) {
      console.error('Creating the User failed:', failureForLog(e))
      error.value = errorStatus(e) === undefined
        ? 'Could not reach the server.'
        : apiErrorMessage(e, 'Could not create the User. Check the username, email and password, then try again.')
    } finally {
      loading.value = false
    }
  }
</script>

<template>
  <main class="invite-page">
    <section v-if="createdUsername" class="modal" role="status">
      <h1 class="modal-title">You're in</h1>
      <p>Your User <strong>{{ createdUsername }}</strong> is ready.</p>
      <div class="modal-actions">
        <a class="modal-submit invite-login" :href="appUrl">Go to Log In</a>
      </div>
    </section>

    <form v-else class="modal" aria-labelledby="invite-title" @submit.prevent="submit">
      <h1 id="invite-title" class="modal-title">Create your User</h1>

      <label class="modal-label" for="invite-username">Username</label>
      <input
        id="invite-username"
        v-model.trim="username"
        class="modal-input"
        required
        minlength="3"
        maxlength="32"
        pattern="[^:]+"
        title="3 to 32 characters, without a colon"
        autocomplete="username"
        autocapitalize="none"
        autocorrect="off"
        spellcheck="false"
        :disabled="loading"
      />

      <label class="modal-label" for="invite-email">Email</label>
      <input
        id="invite-email"
        v-model.trim="email"
        class="modal-input"
        type="email"
        required
        maxlength="254"
        autocomplete="email"
        :disabled="loading"
      />

      <label class="modal-label" for="invite-password">Password</label>
      <input
        id="invite-password"
        v-model="password"
        class="modal-input"
        type="password"
        required
        minlength="10"
        maxlength="72"
        autocomplete="new-password"
        aria-describedby="invite-password-hint"
        :disabled="loading"
      />
      <p id="invite-password-hint" class="modal-field-hint">At least 10 characters.</p>

      <p v-if="error" class="modal-error" role="alert">{{ error }}</p>

      <div class="modal-actions">
        <button class="modal-submit" type="submit" :disabled="loading">
          {{ loading ? 'Creating…' : 'Create User' }}
        </button>
      </div>
    </form>
  </main>
</template>

<style scoped>
.invite-page {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 100vh;
  min-height: 100dvh;
  padding: 12px;
  box-sizing: border-box;
}

.invite-page .modal {
  width: min(480px, 100%);
  max-height: none;
  box-sizing: border-box;
}

.invite-login {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
}
</style>
