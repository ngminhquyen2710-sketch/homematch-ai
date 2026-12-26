(function() {
  function initVisualGuide() {
    var slides = document.querySelectorAll('.guide-slide');
    if (!slides.length) return;

    var totalSlides = slides.length;
    var currentSlide = 1;

    var prevBtns = document.querySelectorAll('.js-guide-prev');
    var nextBtns = document.querySelectorAll('.js-guide-next');
    var counterEls = document.querySelectorAll('.js-guide-counter');
    var stepNameEls = document.querySelectorAll('.js-guide-name');
    var progressBar = document.querySelector('.guide-progress-bar-fill');
    var pillBtns = document.querySelectorAll('.guide-pill-btn');

    var slideTitles = [
      'Tổng quan 3 cột làm việc',
      'Tiếp nhận khách hàng',
      'Trao đổi & gửi tin nhắn',
      'Trợ lý AI & hồ sơ nhu cầu',
      'Tìm nhà & nới lỏng',
      'Đọc điểm số phù hợp',
      'Chọn & gửi đề xuất',
      'Đóng chat & hoàn thành'
    ];

    function showSlide(slideIndex) {
      if (slideIndex < 1) slideIndex = 1;
      if (slideIndex > totalSlides) slideIndex = totalSlides;
      currentSlide = slideIndex;

      slides.forEach(function(slide, idx) {
        var active = (idx + 1 === currentSlide);
        slide.classList.toggle('is-active', active);
        slide.setAttribute('aria-hidden', active ? 'false' : 'true');
      });

      counterEls.forEach(function(el) {
        el.textContent = 'Bước ' + currentSlide + ' / ' + totalSlides;
      });

      stepNameEls.forEach(function(el) {
        el.textContent = slideTitles[currentSlide - 1] || '';
      });

      if (progressBar) {
        var pct = (currentSlide / totalSlides) * 100;
        progressBar.style.width = pct + '%';
      }

      pillBtns.forEach(function(pill, idx) {
        var active = (idx + 1 === currentSlide);
        pill.classList.toggle('is-active', active);
        pill.setAttribute('aria-pressed', active ? 'true' : 'false');
      });

      prevBtns.forEach(function(btn) {
        btn.disabled = (currentSlide === 1);
      });

      nextBtns.forEach(function(btn) {
        btn.disabled = (currentSlide === totalSlides);
        if (currentSlide === totalSlides) {
          btn.textContent = 'Đã hoàn thành';
        } else {
          btn.textContent = 'Tiếp theo';
        }
      });
    }

    prevBtns.forEach(function(btn) {
      btn.addEventListener('click', function() {
        showSlide(currentSlide - 1);
      });
    });

    nextBtns.forEach(function(btn) {
      btn.addEventListener('click', function() {
        showSlide(currentSlide + 1);
      });
    });

    pillBtns.forEach(function(pill) {
      pill.addEventListener('click', function() {
        var target = parseInt(pill.getAttribute('data-target-slide'), 10);
        if (!isNaN(target)) {
          showSlide(target);
        }
      });
    });

    document.addEventListener('keydown', function(e) {
      var activeEl = document.activeElement;
      if (activeEl && (activeEl.tagName === 'INPUT' || activeEl.tagName === 'TEXTAREA')) {
        return;
      }
      if (e.key === 'ArrowRight') {
        showSlide(currentSlide + 1);
      } else if (e.key === 'ArrowLeft') {
        showSlide(currentSlide - 1);
      }
    });

    showSlide(1);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initVisualGuide);
  } else {
    initVisualGuide();
  }
})();
