import test from 'node:test';
import assert from 'node:assert/strict';
import { authErrorMessage } from '../lib/auth-errors.js';

const error = (message, status) => Object.assign(new Error(message), { status });

test('known English auth errors are shown in Vietnamese', () => {
  assert.equal(authErrorMessage(error('Credentials are unavailable', 401)),
    'Tên đăng nhập hoặc mật khẩu không chính xác. Vui lòng kiểm tra lại.');
  assert.match(authErrorMessage(error('MFA verification failed', 401)), /Mã xác thực không đúng/);
  assert.match(authErrorMessage(error('Sign in again', 401)), /đăng nhập lại/);
});

test('unknown English messages fall back to Vietnamese by status, Vietnamese messages pass through', () => {
  assert.equal(authErrorMessage(error('Some new backend error', 403)), 'Tài khoản không có quyền truy cập trang này.');
  assert.match(authErrorMessage(error('Upstream failure', 503)), /Hệ thống đang bận/);
  assert.equal(authErrorMessage(error('Tài khoản demo không khả dụng.', 403)), 'Tài khoản demo không khả dụng.');
  assert.equal(authErrorMessage(error('Weird', undefined), 'Fallback riêng'), 'Fallback riêng');
});
